"""Инспектор antennaarray: готовые распределения L4, без повторного моделирования."""

import numpy as np

from planner.errors import PlannerError
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask


def quality_data(entity):
    """Выбрать сохранённый результат ScienceEvaluation/PlanEvaluation/Dataset."""
    science = getattr(entity, "science", None) or entity
    result = getattr(science, "inference", {}).get("antenna_quality")
    if result is None:
        result = getattr(entity, "arrays", {}).get("antenna_quality")
    if not result or result.get("schema_version") != "antenna-quality-1.0":
        raise PlannerError("PLOT_EMPTY", "Выберите новую научную оценку антенной сети с показателями участия/покрытия")
    return result


def quality_metadata(entity):
    """Малый каталог для выбора станции; histogram/telemetry в браузер не отправляются."""
    result = quality_data(entity)
    sky = result["sky_coverage"]
    return {"metrics": result["metrics"], "metric_units": result["metric_units"],
            "station_ids": sorted(result["station_scan_counts"]), "sky_status": sky["status"],
            "nside": sky.get("nside"), "window_s": sky.get("window_s")}


class AntennaQuality(ScenarioTask):
    """Малый каталог показателей антенной сети для выбора представления."""

    TASK = 'antenna_quality'
    PARAMETERS_SCHEMA = object_schema(error_code='1018_REPORT_ARGUMENT_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True

    def _read(self, obj, attributes):
        subject = getattr(obj, 'science', None) or obj
        return quality_metadata(self.planner.materialize(subject))

    run_planevaluation = _read
    run_scienceevaluation = _read
    run_syntheticdataset = _read


def draw_quality(figure, axis, entity, kind, field):
    """Построить статистику выполненных сканов, включая явно нулевое участие."""
    result = quality_data(entity)
    if kind == "antenna_participation":
        counts = result["station_scan_counts"]
        keys = sorted(counts)
        axis.bar(range(len(keys)), [counts[key] for key in keys], color="#157a87")
        axis.set(xticks=range(len(keys)), xticklabels=keys, ylabel="Успешные сетевые сканы",
                 xlabel="Станция", title="Участие станций в выполненных наблюдениях")
        return
    sky = result["sky_coverage"]
    if sky["status"] != "computed":
        raise PlannerError("PLOT_EMPTY", "Задайте science.sky_coverage (nside, window_s) и пересчитайте научную оценку")
    if kind == "antenna_coverage_time":
        # Пустые окна имеют 0; число точек зависит от непустых окон, не горизонта.
        x, y = [0.], [0.]
        station_id = None if field in (None, "", "celestial") else field.removeprefix("station:")
        if station_id is not None and (not field.startswith("station:") or station_id not in sky["stations"]):
            raise PlannerError("PLOT_FIELD_INVALID", "Выберите существующую станцию антенной сети")
        for row in sky["windows"]:
            x.extend((row["start_s"], row["end_s"]))
            histogram = row if station_id is None else row["stations"].get(station_id, {})
            y.extend((histogram.get("occupied_fraction", 0.), 0.))
        axis.step(x, y, where="post", color="#157a87")
        frame = "ICRF" if station_id is None else "az/el станции " + station_id
        axis.set(xlabel="Время от эпохи, с", ylabel="Доля ячеек всей сферы",
                 title=f"Покрытие {frame} по интервалам {sky['window_s']:g} с; nside={sky['nside']}")
        return
    from astropy import units as u
    from astropy_healpix import HEALPix
    celestial = field in (None, "", "celestial")
    if celestial:
        histogram, label = sky["celestial"], "ICRF: прямое восхождение и склонение"
    else:
        if not field.startswith("station:") or field[8:] not in sky["stations"]:
            raise PlannerError("PLOT_FIELD_INVALID", "Выберите существующую станцию антенной сети")
        histogram, label = sky["stations"][field[8:]], "Станция " + field[8:] + ": азимут и высота"
    if not histogram["pixel_ids"]:
        raise PlannerError("PLOT_EMPTY", "Для выбранного направления нет успешных сканов")
    hp = HEALPix(nside=sky["nside"], order=sky["order"])
    lon, lat = hp.healpix_to_lonlat(np.asarray(histogram["pixel_ids"], dtype=np.int64))
    longitude = (lon.to_value(u.rad) + np.pi) % (2 * np.pi) - np.pi
    artist = axis.scatter(-longitude if celestial else longitude, lat.to_value(u.rad),
                          c=histogram["counts"], s=28, cmap="viridis")
    figure.colorbar(artist, ax=axis, label="Число сканов в ячейке")
    ticks = np.arange(-150, 151, 30)
    axis.set_xticks(np.deg2rad(ticks), [f"{(-x if celestial else x) % 360}°" for x in ticks])
    latitude_ticks = np.arange(-60, 61, 30)
    axis.set_yticks(np.deg2rad(latitude_ticks), [f"{x}°" for x in latitude_ticks])
    axis.set(title=f"{label}; центры HEALPix ячеек, nside={sky['nside']}",
             xlabel="RA возрастает влево" if celestial else "Азимут возрастает вправо",
             ylabel="Dec" if celestial else "Высота")
