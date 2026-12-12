"""Выбор калибратора по данным каталога и заданным научным требованиям."""

import math
from copy import deepcopy
import numpy as np
from astropy.time import TimeDelta

from planner.domain.data import require_table
from planner.errors import PlannerError
from planner.physics.astrometry import CALIBRATION
from planner.physics.instrumentation.instrument_bands import validate_frequency
from planner.physics.astrometry.geometry import source_coordinates
from planner.physics.astrometry.geometry import unit_direction
from planner.physics.astrometry.time import utc_time


CALIBRATION_ROLES = {"flux", "phase", "bandpass", "instrumental"}
QUALITY_FIELDS = ("bands", "max_separation_deg", "minimum_flux_jy", "minimum_compactness",
                  "max_fractional_variability", "max_measurement_age_days")


class CalibrationSourceSelector:
    """Stable не выводится из имени источника; нужны измерения и provenance."""

    def select(self, science_source, catalogue, *, bands, max_separation_deg,
               minimum_flux_jy, minimum_compactness, max_fractional_variability,
               epoch_utc, max_measurement_age_days, visibility_check):
        """Вернуть подходящих кандидатов в порядке углового расстояния и их evidence."""
        validate_calibration_requirements(bands=bands, max_separation_deg=max_separation_deg,
            minimum_flux_jy=minimum_flux_jy, minimum_compactness=minimum_compactness,
            max_fractional_variability=max_fractional_variability, max_measurement_age_days=max_measurement_age_days)
        target = unit_direction(*source_coordinates(science_source))
        epoch = calibration_time(epoch_utc)
        candidates, rejected = [], []
        for source in catalogue:
            if source.get("enabled", True) is not True:
                rejected.append({"source_id": source["source_id"], "reasons": ["disabled"]})
                continue
            reason = []
            angle = math.degrees(math.acos(float(np.clip(target @ unit_direction(*source_coordinates(source)), -1, 1))))
            if angle > max_separation_deg:
                reason.append("angular_separation")
            evidence = source.get("measurements", {})
            for band in bands:
                measurement = evidence.get(band)
                if not measurement:
                    reason.append(f"missing_band:{band}")
                    continue
                begin, end = measurement_interval(measurement, max_measurement_age_days)
                if not begin <= epoch <= end:
                    reason.append(f"measurement_age:{band}")
                if not measurement.get("evidence_ref"):
                    reason.append(f"missing_evidence:{band}")
                if measurement["flux_jy"] < minimum_flux_jy[band]:
                    reason.append(f"flux:{band}")
                if measurement["compact_fraction"] < minimum_compactness:
                    reason.append(f"compactness:{band}")
                if measurement["fractional_variability"] > max_fractional_variability:
                    reason.append(f"variability:{band}")
            if not visibility_check(source):
                reason.append("visibility")
            record = {"source_id": source["source_id"], "separation_deg": angle, "evidence": evidence}
            if reason:
                rejected.append(record | {"reasons": reason})
            else:
                candidates.append(record)
        return {"candidates": sorted(candidates, key=lambda value: value["separation_deg"]), "rejected": rejected}

    def select_for_observation(self, science_source, catalogue, *, role, transition_probe, **requirements):
        """Quality filter, фактический transition oracle, выбор по длительности.

transition_probe(source) должен вернуть success, duration_s и certificate
своего L3 rollout в текущем состоянии. Угловое расстояние не заменяет slew.
Выбор оптимален только среди рассмотренных допустимых калибраторов при этом
входном состоянии; после изменения prefix сертификат нужно получить заново.
"""
        catalogue = require_catalogue(catalogue)
        if role not in CALIBRATION_ROLES:
            raise PlannerError("CALIBRATION_CATALOGUE_INVALID", "Нужны каталог калибраторов и допустимая роль")
        sources = {s["source_id"]: s for s in catalogue.data["sources"]}
        accepted = [s for s in catalogue.data["sources"] if role in s["roles"]]
        result = self.select(science_source, accepted, **requirements)
        result["rejected"].extend({"source_id": s["source_id"], "reasons": ["role"]}
                                  for s in catalogue.data["sources"] if role not in s["roles"])
        ranked = []
        for candidate in result["candidates"]:
            source = sources[candidate["source_id"]]
            probe = transition_probe(source)
            if probe.get("success") is not True:
                result["rejected"].append(candidate | {"reasons": ["transition_unconfirmed"], "transition": probe})
                continue
            duration = probe.get("duration_s")
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 <= duration < math.inf or not probe.get("certificate"):
                raise PlannerError("CALIBRATION_PROBE_INVALID", "L3 должен подтвердить длительность и сертификат перехода")
            ranked.append(candidate | {"transition": probe, "priority": source["priority"]})
        ranked.sort(key=lambda s: (s["transition"]["duration_s"], -s["priority"], s["source_id"]))
        return {"selected": ranked[0] if ranked else None, "candidates": ranked, "rejected": result["rejected"]}


def calibration_time(value):
    """UTC из каталога; разности Time учитывают SI-секунды, включая leap seconds."""
    return utc_time(value)


QUALITY_QUANTITIES = ("flux_jy", "compact_fraction", "fractional_variability")


def measurement_evidence(measurement):
    """Spacecraft/svlbi: независимое происхождение каждой характеристики.

    Общая epoch/evidence означает явно заданный общий источник трёх величин.
    При раздельном обновлении нужны все три записи; отсутствующие не дополняются
    свежей датой другого показателя. support_epochs_utc хранит даты измерений,
    поддерживающих оценку, если они известны отдельно от даты самой оценки.
    """
    return deepcopy(_checked_evidence(measurement)[0])


def _checked_evidence(measurement):
    dates = []
    try:
        entries = measurement.get("quantity_evidence")
        if entries is None:
            entries = {key: {"epoch_utc": measurement["epoch_utc"], "evidence_ref": measurement["evidence_ref"]}
                       for key in QUALITY_QUANTITIES}
        if not isinstance(entries, dict) or set(entries) != set(QUALITY_QUANTITIES):
            raise ValueError("all three quantities required")
        for entry in entries.values():
            if not isinstance(entry["evidence_ref"], str) or not entry["evidence_ref"].strip():
                raise ValueError("evidence_ref")
            dates.append(calibration_time(entry["epoch_utc"]))
            support = entry.get("support_epochs_utc", [])
            if not isinstance(support, list):
                raise ValueError("support epochs")
            for instant in support:
                dates.append(calibration_time(instant))
        return entries, dates
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("CALIBRATION_EVIDENCE_INVALID", "Нужны даты UTC и источники всех характеристик калибратора") from error


def measurement_interval(measurement, max_age_days):
    """Пересечение сроков годности всех evidence; политика возраста задана пользователем.

    Дата fitted flux не обновляет возраст исходных измерений и остальных
    характеристик. Дни здесь равны 86400 SI-секундам, как в quality selector.
    Пустое пересечение возвращается с begin > end и исключается планировщиком.
    """
    dates = _measurement_dates(measurement, max_age_days)
    return max(dates), min(dates) + TimeDelta(max_age_days * 86400., format="sec")


def measurement_offsets(measurement, max_age_days, epoch):
    """Границы относительно эпохи миссии без лишнего перевода в JD и обратно.

    Это сохраняет точные заданные 100 s при общей эпохе, чтобы погрешность
    округления Time не выталкивала конец окна с целочисленной сетки GDS.
    """
    offsets = [float((date - epoch).to_value("sec")) for date in _measurement_dates(measurement, max_age_days)]
    return max(offsets), min(offsets) + max_age_days * 86400.


def measurement_windows(windows, calibrator, request, epoch, duration):
    """Keep intervals that cover the full exposure in all requested bands."""
    # Требуем измерения, пригодные на всём интервале калибровки, включая конец.
    for band in request["bands"]:
        measurement = calibrator["measurements"].get(band)
        if not measurement:
            return []
        begin, end = measurement_offsets(measurement, request["max_measurement_age_days"], epoch)
        windows = [(max(a, begin), min(b, end)) for a, b in windows]
    return [(a, b) for a, b in windows if b - a >= duration]


def _measurement_dates(measurement, max_age_days):
    """Все независимые даты качества и опорных измерений модели потока."""
    if type(max_age_days) not in (int, float) or not 0 <= max_age_days < math.inf:
        raise PlannerError("CALIBRATION_EVIDENCE_INVALID", "Возраст измерений должен быть конечным и неотрицательным")
    return _checked_evidence(measurement)[1]


def validate_calibration_requirements(*, bands, max_separation_deg, minimum_flux_jy,
                                      minimum_compactness, max_fractional_variability, max_measurement_age_days):
    """Пустые диапазоны, NaN и неизвестные пороги не ослабляют quality filter."""
    try:
        numbers = [max_separation_deg, minimum_compactness, max_fractional_variability,
                   max_measurement_age_days, *minimum_flux_jy.values()]
        valid = (isinstance(bands, list) and bool(bands) and len(bands) == len(set(bands))
                 and all(isinstance(b, str) and b for b in bands) and not set(bands) - minimum_flux_jy.keys()
                 and all(not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in numbers)
                 and max_separation_deg <= 180 and minimum_compactness <= 1)
    except (AttributeError, TypeError, ValueError):
        valid = False
    if not valid:
        raise PlannerError("CALIBRATION_REQUIREMENTS_INVALID", "Задайте конечные пороги качества и покрытие диапазонов калибратора")


def _calibration_valid(product):
    try:
        ids = [s["source_id"] for s in product.data["sources"]]
        if len(ids) != len(set(ids)) or any(not isinstance(v, str) or not v for v in ids):
            return False
        for source in product.data["sources"]:
            if (source["frame"] != "ICRF" or not 0 <= source["ra_rad"] < 2 * math.pi
                    or not -math.pi / 2 <= source["dec_rad"] <= math.pi / 2
                    or not 0 <= source["priority"] < math.inf or not source["roles"]
                    or not set(source["roles"]) <= CALIBRATION_ROLES
                    or not source["measurements"] or type(source.get("enabled", True)) is not bool):
                return False
            for measurement in source["measurements"].values():
                _checked_evidence(measurement)
                if (not measurement["epoch_utc"] or not measurement["evidence_ref"]
                        or not 0 <= measurement["flux_jy"] < math.inf
                        or not 0 <= measurement["compact_fraction"] <= 1
                        or not 0 <= measurement["fractional_variability"] < math.inf):
                    return False
        return True
    except (KeyError, TypeError, ValueError, PlannerError):
        return False


def require_catalogue(value):
    return require_table(value, CALIBRATION, "sources", validate=_calibration_valid)


def saved_catalogue(scenario, section):
    """Read the recorded catalogue and check any measured frequencies against the receiver."""
    catalogue = require_catalogue(scenario.config.get(section, {}).get("catalogue"))
    validate_catalogue_frequencies(catalogue, scenario.config.get('receiver_bands'))
    return catalogue


def calibration_sources(scenario):
    """Канонические координаты калибраторов без изменения физического snapshot."""
    return saved_catalogue(scenario, "calibration").data["sources"] if scenario.scenario == "spacecraft" and scenario.config.get("calibration") else []


def svlbi_sources(scenario):
    """Общие для L2/L4 координаты; физический snapshot сценария не изменяется."""
    sources = {s["source_id"]: s for s in scenario.config["sources"]}
    calibrators = None
    if scenario.scenario == "svlbi" and scenario.config.get("svlbi_calibration"):
        calibrators = saved_catalogue(scenario, "svlbi_calibration").data["sources"]
        for source in calibrators:
            previous = sources.get(source["source_id"])
            if previous and any(previous.get(k) != source[k] for k in ("frame", "ra_rad", "dec_rad")):
                raise PlannerError("CALIBRATION_SOURCE_CONFLICT", "Координаты калибратора расходятся с каталогом сценария")
            sources[source["source_id"]] = source
    return sources, calibrators


def resolved_sources(scenario):
    """Return all sources by ID for an interferometry observation."""
    return svlbi_sources(scenario)[0]


def validate_catalogue_frequencies(catalogue, receiver_bands):
    """Известные частоты требуют RF контракта; остальным калибровкам он не навязан.

    Смена RF границ не делает старую измеренную частоту совместимой с приёмником.
    Если частота не задана, принадлежность измерения каталожной группе не
    превращается в выдуманную частоту и не требует модели радиоприёмника.
    """
    for source in catalogue.data['sources']:
        for band, measurement in source['measurements'].items():
            records = [measurement.get('flux_estimate', {}),
                       measurement.get('quantity_evidence', {}).get('flux_jy', {})]
            for record in records:
                if 'frequency_hz' in record:
                    validate_frequency(receiver_bands, band, record['frequency_hz'])
