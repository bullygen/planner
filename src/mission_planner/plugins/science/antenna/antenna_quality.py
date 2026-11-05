"""Antennaarray L4 → L1: участие станций, заданное качество и покрытие неба.

Сетевой scan считается один раз, независимо от числа его baseline delays.
HEALPix предоставляет равновеликие ячейки, scipy.stats.entropy — энтропию
эмпирического распределения. Эти описательные показатели не заменяют ПВЗ GLS.
Источники/определения и границы сравнения: docs/scenarios/antenna/ANTENNA_QUALITY.md.
"""

from collections import Counter
import math

import numpy as np
from astropy import units as u
from astropy_healpix import HEALPix
from scipy.stats import entropy

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import az_el
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.physics.astrometry.geometry import source_coordinates

METRIC_UNITS = {
    "mean_stations_per_scan": "1", "minimum_stations_in_successful_scan": "1",
    "station_scan_count_std": "1", "station_participation_entropy": "1",
    "mean_source_quality_weight": "1", "mean_scan_duration_s": "s",
    "celestial_direction_entropy": "1", "celestial_occupied_pixel_fraction": "1",
    "mean_station_occupied_pixel_fraction": "1", "min_station_occupied_pixel_fraction": "1",
    "min_window_celestial_occupied_fraction": "1",
    "min_window_station_occupied_fraction": "1",
}


def coverage_configuration(config):
    """Явные nside и короткий интервал; большие пустые карты не выделяются.

    2**29 — граница 64-bit индекса HEALPix, не бюджет памяти приложения.
    Размер sparse результата ограничен числом реально исполненных сканов.
    """
    settings = config.get("science", {}).get("sky_coverage")
    if settings is None:
        return None
    if not isinstance(settings, dict) or set(settings) != {"nside", "window_s"}:
        raise PlannerError("SKY_COVERAGE_INVALID", "sky_coverage требует только nside и window_s")
    nside, window = settings["nside"], settings["window_s"]
    if (type(nside) is not int or nside < 1 or nside > 2**29 or nside & (nside - 1)
            or type(window) not in (int, float) or not math.isfinite(window) or window <= 0):
        raise PlannerError("SKY_COVERAGE_INVALID", "nside — степень двух до 2**29; window_s — конечное положительное время")
    return dict(settings)


def _histogram(counts, npix):
    """Нулевое покрытие для пустой выборки; энтропия без наблюдений не определена."""
    total = sum(counts.values())
    return {"samples": total, "occupied_pixels": len(counts),
            "occupied_fraction": len(counts) / npix,
            "entropy": float(entropy(list(counts.values()))) if total else None,
            "pixel_ids": sorted(counts), "counts": [counts[key] for key in sorted(counts)]}


def antenna_quality(execution, records):
    """Описать только успешные scan ID из L4, включая сохранённую историю L3.

    Выборка направления — середина скана; каждый скан имеет вес 1. Для
    отдельной станции геометрия пересчитывается в той же эпохе с теми же EOP.
    Нулевые станции входят в статистику участия. Quality берётся исключительно
    из заданного quality.custom_weight; пропуск не заменяется средним или нулём.
    """
    scenario = execution.schedule.scenario
    if scenario.scenario != "antennaarray":
        raise PlannerError("ENGINE_SCENARIO_MISMATCH", "Метрики наземной сети доступны только antennaarray")
    config = scenario.config
    settings = coverage_configuration(config)
    stations = {row["station_id"]: row for row in config["stations"]}
    sources = {row["source_id"]: row for row in config["sources"]}
    if len(stations) != len(config["stations"]) or not stations or len(sources) != len(config["sources"]):
        raise PlannerError("ANTENNA_QUALITY_INVALID", "Нужны уникальные ID станций и источников")
    observed_ids = {record["scan_id"] for record in records}
    actions = [a for a in execution.executed_actions if a.name in observed_ids and a.kind == "science_scan"]
    if len({a.name for a in actions}) != len(actions) or {a.name for a in actions} != observed_ids:
        raise PlannerError("ANTENNA_QUALITY_INVALID", "L4 ссылается на повторный или неисполненный scan")
    counts = dict.fromkeys(stations, 0)
    participant_counts, quality, durations = [], [], []
    hp = HEALPix(nside=settings["nside"], order="nested") if settings else None
    celestial, local, windows = Counter(), {key: Counter() for key in stations}, {}
    local_windows = {}
    eop = eop_values(config) if hp is not None else None
    for action in actions:
        members = action.resources
        if not members or len(set(members)) != len(members) or set(members) - stations.keys() or action.target_id not in sources:
            raise PlannerError("ANTENNA_QUALITY_INVALID", "Некорректный состав станции/источник исполненного скана")
        participant_counts.append(len(members))
        durations.append(action.duration_s)
        source = sources[action.target_id]
        source_quality = source.get("quality")
        if source_quality is None:
            source_quality = {}
        if not isinstance(source_quality, dict):
            raise PlannerError("ANTENNA_QUALITY_INVALID", "quality должен быть объектом или null")
        weight = source_quality.get("custom_weight")
        if weight is not None and (type(weight) not in (int, float) or not math.isfinite(weight) or weight < 0):
            raise PlannerError("ANTENNA_QUALITY_INVALID", "quality.custom_weight должен быть конечным неотрицательным числом или null")
        quality.append(weight)
        for key in members:
            counts[key] += 1
        if hp is None:
            continue
        midpoint = action.start_s + action.duration_s / 2
        ra, dec = source_coordinates(source)
        pixel = int(hp.lonlat_to_healpix(ra * u.rad, dec * u.rad))
        celestial[pixel] += 1
        window_id = math.floor(midpoint / settings["window_s"])
        windows.setdefault(window_id, Counter())[pixel] += 1
        station_window = local_windows.setdefault(window_id, {})
        for key in members:
            az, el = az_el(source, stations[key], scenario.epoch_utc, midpoint, eop)
            if not all(math.isfinite(x) for x in (az, el)) or not -90 <= el <= 90:
                raise PlannerError("ANTENNA_QUALITY_INVALID", "Неконечное или недопустимое горизонтальное направление")
            local_pixel = int(hp.lonlat_to_healpix((az % 360.) * u.deg, el * u.deg))
            local[key][local_pixel] += 1
            station_window.setdefault(key, Counter())[local_pixel] += 1
    metrics = {
        "mean_stations_per_scan": float(np.mean(participant_counts)) if actions else None,
        "minimum_stations_in_successful_scan": min(participant_counts) if actions else None,
        "station_scan_count_std": float(np.std(list(counts.values()))),
        "station_participation_entropy": float(entropy(list(counts.values()))) if actions else None,
        "mean_source_quality_weight": float(np.mean(quality)) if quality and all(q is not None for q in quality) else None,
        "mean_scan_duration_s": float(np.mean(durations)) if actions else None,
    }
    sky = {"status": "not_configured"}
    if hp is not None:
        npix = int(hp.npix)
        number_windows = math.ceil(scenario.horizon_s / settings["window_s"])
        sky = {"status": "computed", "algorithm": "HEALPix", "order": "nested", **settings,
               "npix": npix, "pixel_area_sr": float(hp.pixel_area.to_value(u.sr)),
               "sample_time": "scan_midpoint", "weight": "one_per_successful_scan", "entropy_base": "e",
               "celestial_frame": "ICRF", "local_frame": "azimuth_elevation",
               "fraction_denominator": "full_sphere_pixels; not visibility-corrected",
               "celestial": _histogram(celestial, npix),
               "stations": {key: _histogram(value, npix) for key, value in local.items()},
               "window_count": number_windows, "empty_window_count": number_windows - len(windows),
               "windows": [{"index": key, "start_s": key * settings["window_s"],
                            "end_s": min((key + 1) * settings["window_s"], scenario.horizon_s),
                            **_histogram(value, npix),
                            "stations": {station: _histogram(hist, npix) for station, hist in local_windows[key].items()}}
                           for key, value in sorted(windows.items())]}
        local_fractions = [row["occupied_fraction"] for row in sky["stations"].values()]
        metrics.update(celestial_direction_entropy=sky["celestial"]["entropy"],
                       celestial_occupied_pixel_fraction=sky["celestial"]["occupied_fraction"],
                       mean_station_occupied_pixel_fraction=float(np.mean(local_fractions)),
                       min_station_occupied_pixel_fraction=min(local_fractions),
                       min_window_celestial_occupied_fraction=(0. if sky["empty_window_count"] else
                           min(row["occupied_fraction"] for row in sky["windows"])),
                       min_window_station_occupied_fraction=(0. if sky["empty_window_count"] or
                           any(len(row["stations"]) < len(stations) for row in sky["windows"]) else
                           min(hist["occupied_fraction"] for row in sky["windows"] for hist in row["stations"].values())))
    return {"schema_version": "antenna-quality-1.0", "metrics": metrics, "metric_units": dict(METRIC_UNITS),
            "station_scan_counts": counts, "source_quality": {"field": "quality.custom_weight",
                "missing_scans": sum(q is None for q in quality)}, "sky_coverage": sky}
