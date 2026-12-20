"""Antennaarray и spacecraft/svlbi: имена, единицы, времена и каналы отсчётов L3."""

from itertools import chain
from planner.ports import TelemetryView
from planner.physics.telemetry.telemetry_fields import ANTENNA_FIELDS
from planner.physics.telemetry.telemetry_fields import is_wheel_margin
from planner.physics.telemetry.telemetry_fields import spacecraft_field

from planner.plugins.twin.antenna.antenna_units import DRIVE_UNITS


def describe(field, scenario):
    """Метаданные величины и её собственного момента отсчёта."""
    kind = getattr(scenario, "scenario", None)
    if kind in {"spacecraft", "svlbi"}:
        from planner.plugins.twin.spacecraft.radio.link_views import description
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
    time_field, time_note = "time_s", ""
    if kind == "antennaarray":
        if field in DRIVE_UNITS:
            time_field, time_note = "end_s", "Время отсчёта — конец скана."
        elif field == "elevation_margin_deg":
            time_note = "Минимальный запас за скан показан в момент начала скана."
        elif field == "slew_duration_s":
            time_field, time_note = "slew_start_s", "Длительность перенаведения показана в момент начала перенаведения."
    return {"field": field, "label": label, "unit": unit, "zero_limit": bool(zero_limit), "time_note": time_note,
            "time_field": time_field,
            "status_labels": {"not_modeled": "Тепловая модель не задана", "lumped_unconfirmed_inputs": "Тепловые параметры требуют подтверждения", "lumped_sandbox": "Учебная тепловая модель", "authoritative": "Табличная мощность", "configured": "Мощность задана в конфигурации", "derived": "Мощность рассчитана по составу устройств"},
            "status_field": {"temperature_k": "thermal_status", "formatter_power_w": "formatter_power_status"}.get(field)}


def group_metadata(row, component):
    """Ключ ряда и подпись физически независимого канала."""
    from planner.plugins.twin.spacecraft.radio.link_views import group_metadata as link_group
    link = link_group(row, component)
    if link is not None:
        return link
    # Разные таблицы, станции и компоненты нельзя соединять в одну кривую.
    table, station = str(row.get("table", "")), str(row.get("station_id", ""))
    parts = [{"telemetry": "SOAP: динамика", "ephemeris": "SOAP: эфемериды"}.get(table, table)]
    if station:
        parts.append("Станция " + station)
    if component is not None:
        parts.append(f"Группа {component + 1}")
    label = ", ".join(filter(None, parts)) or "Расчёт модели"
    return (table, station, component), {"label": label, "component": component, "table": table, "station_id": station}


def include_antenna_history(rows, scenario):
    """Итератор не копирует массив истории ради визуализации."""
    from planner.plugins.twin.antenna.tracking.execution import execution_checkpoint
    checkpoint = execution_checkpoint(scenario, require_history=True)
    return chain(checkpoint["history"]["telemetry"], rows) if checkpoint else rows


def provide_telemetry(scenario):
    """Выбрать только формат штатной модели."""
    kind = getattr(scenario, "scenario", None)
    if kind not in ("antennaarray", "spacecraft", "svlbi"):
        return None
    from planner.plugins.twin.spacecraft.radio.link_views import project_rows
    return TelemetryView(describe=describe, group=group_metadata,
        augment_schedule_rows=include_antenna_history if kind == "antennaarray" else None,
        excluded_fields=("time_s", "start_s", "end_s", "slew_start_s", "link_index", "mount_solution_index"),
        preferred_fields=("elevation_margin_deg",) if kind == "antennaarray" else ("battery_charge_ah",),
        project_rows=project_rows if kind in {"spacecraft", "svlbi"} else None)
