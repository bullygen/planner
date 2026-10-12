"""Каталоги ICRF встроенных астрономических сценариев: график сохранённых координат."""

import numpy as np
from mission_planner.app.extensions import PlotView
from mission_planner.errors import PlannerError


def sky_scenario(entity):
    """Найти сохранённый каталог, не загружая научные массивы."""
    allocation = getattr(entity, "allocation", entity)
    intent = getattr(allocation, "intent", allocation)
    subject = getattr(intent, "schedule", intent)
    return subject if hasattr(subject, "config") else getattr(subject, "scenario", None)


def draw_catalogue(figure, axis, entity, kind, field):
    """Показать известные координаты; карта не утверждает видимость."""
    scenario = sky_scenario(entity)
    rows = scenario.config.get("sources", []) if scenario is not None else []
    rows = [s for s in rows if s.get("frame") == "ICRF" and isinstance(s.get("ra_rad"), (int, float))
            and isinstance(s.get("dec_rad"), (int, float)) and 0 <= s["ra_rad"] < 2 * np.pi
            and -np.pi / 2 <= s["dec_rad"] <= np.pi / 2]
    if not rows:
        raise PlannerError("PLOT_EMPTY", "Нет источников с координатами ICRF")
    mode_labels = {"point": "Точка", "scan_bkna": "Скан БКНА", "scan_spacecraft": "Скан КА",
                   "spectral_survey": "Кандидат обзора", "calibration": "Калибратор", "catalogue": "Источник"}
    for mode in sorted({s.get("mode", "catalogue") for s in rows}):
        selected = [s for s in rows if s.get("mode", "catalogue") == mode]
        ra = np.asarray([s["ra_rad"] for s in selected])
        axis.scatter(-((ra + np.pi) % (2 * np.pi) - np.pi), [s["dec_rad"] for s in selected],
                     s=9, alpha=.7, label=mode_labels.get(mode, mode))
    ticks = np.arange(-150, 151, 30)
    axis.set_xticks(np.deg2rad(ticks), [f"{(-x) % 360}°" for x in ticks])
    latitude_ticks = np.arange(-60, 61, 30)
    axis.set_yticks(np.deg2rad(latitude_ticks), [f"{x}°" for x in latitude_ticks])
    axis.set(title="Каталог ICRF: прямое восхождение и склонение", xlabel="RA возрастает влево", ylabel="Dec")
    axis.legend(loc="lower center", bbox_to_anchor=(.5, -.26), ncol=3, fontsize=8)


def provide_catalogue_plot(entity, kind):
    """ICRF-представление только для астрономических входов."""
    scenario = sky_scenario(entity)
    if kind != "sky" or getattr(scenario, "scenario", None) not in ("antennaarray", "spacecraft", "svlbi"):
        return None
    return PlotView(draw=draw_catalogue, subject=lambda item, kind: sky_scenario(item), projection="aitoff")
