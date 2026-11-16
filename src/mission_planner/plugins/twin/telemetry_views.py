"""Antennaarray и spacecraft/svlbi: имена, единицы, времена и каналы отсчётов L3."""

from itertools import chain
from mission_planner.app.extensions import TelemetryView
from mission_planner.physics.telemetry.telemetry_fields import ANTENNA_FIELDS
from mission_planner.physics.telemetry.telemetry_fields import is_wheel_margin
from mission_planner.physics.telemetry.telemetry_fields import spacecraft_field

_ANTENNA_END_FIELDS = {"az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s", "cumulative_slew_deg", "long_slew_count"}


def describe(field, scenario):
    """Метаданные величины и её собственного момента отсчёта."""
    kind = getattr(scenario, "scenario", None)
    if kind in {"spacecraft", "svlbi"}:
        from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import description
        link = description(field)
        if link is not None:
            return link
    description = ANTENNA_FIELDS.get(field) if kind == "antennaarray" else spacecraft_field(field) if kind in {"spacecraft", "svlbi"} else None
    label, unit = description or (field, None)
    zero_limit = field == "elevation_margin_deg" if kind == "antennaarray" else (
        kind in {"spacecraft", "svlbi"} and (is_wheel_margin(field) or field in {
            "battery_reserve_margin_ah", "angular_rate_margin_rad_s", "memory_free_bytes",
            *[f"anti_{b}_margin_deg" for b in ("earth", "sun", "moon")],
        })
    )
    if kind in {"spacecraft", "svlbi"}:
        for constraint in scenario.config.get("orientation", {}).get("shield_face_constraints", []):
            if field == f"shield_{constraint['name']}_margin_deg":
                label, unit, zero_limit = "Запас угла грани экрана: " + constraint["name"], "°", True
    time_note = ""
    if kind == "antennaarray":
        if field in _ANTENNA_END_FIELDS:
            time_note = "Время отсчёта — конец скана."
        elif field == "elevation_margin_deg":
            time_note = "Минимальный запас за скан показан в момент начала скана."
        elif field == "slew_duration_s":
            time_note = "Длительность перенаведения показана в момент начала перенаведения."
    return {"field": field, "label": label, "unit": unit, "zero_limit": bool(zero_limit), "time_note": time_note,
            "time_field": "end_s" if kind == "antennaarray" and field in _ANTENNA_END_FIELDS else "slew_start_s" if kind == "antennaarray" and field == "slew_duration_s" else "time_s",
            "status_labels": {"not_modeled": "Тепловая модель не задана", "lumped_unconfirmed_inputs": "Тепловые параметры требуют подтверждения", "lumped_sandbox": "Учебная тепловая модель", "authoritative": "Табличная мощность", "configured": "Мощность задана в конфигурации", "derived": "Мощность рассчитана по составу устройств"},
            "status_field": {"temperature_k": "thermal_status", "formatter_power_w": "formatter_power_status"}.get(field)}


def _group(row, component):
    # Разные таблицы/станции/компоненты никогда не соединяются в одну кривую.
    return str(row.get("table", "")), str(row.get("station_id", "")), component


def _group_label(key):
    table, station, component = key
    parts = [{"telemetry": "SOAP: динамика", "ephemeris": "SOAP: эфемериды"}.get(table, table)]
    if station:
        parts.append("Станция " + station)
    if component is not None:
        parts.append(f"Группа {component + 1}")
    return " · ".join(filter(None, parts)) or "Расчёт модели"



def group_metadata(row, component):
    """Ключ ряда и подпись физически независимого канала."""
    from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import group_metadata as link_group
    link = link_group(row, component)
    if link is not None:
        return link
    key = _group(row, component)
    return key, {"label": _group_label(key), "component": component, "table": key[0], "station_id": key[1]}


def include_antenna_history(rows, scenario):
    """Итератор не копирует массив истории ради визуализации."""
    from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
    checkpoint = execution_checkpoint(scenario, require_history=True)
    return chain(checkpoint["history"]["telemetry"], rows) if checkpoint else rows


def provide_telemetry(scenario):
    """Выбрать только формат штатной модели."""
    kind = getattr(scenario, "scenario", None)
    if kind not in ("antennaarray", "spacecraft", "svlbi"):
        return None
    from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import project_rows
    return TelemetryView(describe=describe, group=group_metadata,
        augment_schedule_rows=include_antenna_history if kind == "antennaarray" else None,
        excluded_fields=("time_s", "start_s", "end_s", "slew_start_s", "link_index", "mount_solution_index"),
        preferred_fields=("elevation_margin_deg",) if kind == "antennaarray" else ("battery_charge_ah",),
        project_rows=project_rows if kind in {"spacecraft", "svlbi"} else None)
