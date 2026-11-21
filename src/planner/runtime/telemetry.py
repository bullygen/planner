"""Обработка числовых рядов L3; единицы, часы величин и каналы объявляет модель."""

import math
from numbers import Real

from planner.runtime.extensions import telemetry_view
from planner.errors import PlannerError

_COORDINATES = {"time_s", "start_s", "end_s"}


def _number(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


def trace_context(entity, *, plugins=None, rows=None):
    """Выбрать trace текущего результата; пустой неуспешный twin не заменять старым."""
    twin = getattr(entity, "twin", None)
    if twin is None and hasattr(entity, "telemetry"):
        twin = entity
    schedule = getattr(entity, "schedule", entity)
    if twin is not None:
        if rows is None:
            rows = twin.telemetry
        violations = twin.feedback.violations
        success = twin.success
    else:
        if rows is None:
            rows = getattr(schedule, "state_trace", [])
        violations = getattr(schedule, "violations", [])
        success = None  # state_trace сам по себе не является успешным TwinRunResult.
    scenario = getattr(schedule, "scenario", None)
    view = telemetry_view(scenario, plugins)
    if twin is None and view is not None and view.augment_schedule_rows is not None:
        rows = view.augment_schedule_rows(rows, scenario)
    if view is not None and view.project_rows is not None:
        rows = view.project_rows(rows, scenario)
    return rows, scenario, violations, success


def _description(field, scenario, view):
    description = {"field": field, "label": field, "unit": None, "zero_limit": False,
                   "time_note": "", "time_field": "time_s", "status_field": None}
    if view is not None:
        description.update(view.describe(field, scenario))
    return description


def _group(row, component, view):
    if view is not None:
        return view.group(row, component)
    table, resource = str(row.get("table", "")), str(row.get("resource_id", ""))
    label = " · ".join(filter(None, (table, resource, f"Компонента {component + 1}" if component is not None else ""))) or "Расчёт модели"
    devices=tuple((key,str(row[key])) for key in ("station_id","spacecraft_id","instrument_id","sensor_id","device_id","channel_id")
                  if isinstance(row.get(key),(str,int)))
    if devices:
        identities=" · ".join(value for _,value in devices)
        return (table,resource,component,devices), {"label":identities+" · "+label,"component":component,
                                                    "table":table,"resource_id":resource,**dict(devices)}
    return (table, resource, component), {"label": label, "component": component, "table": table, "resource_id": resource}



def _samples(row, field):
    value = row.get(field)
    if _number(value):
        yield None, float(value)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            if _number(item):
                yield index, float(item)




def telemetry_summary(entity, *, plugins=None):
    """Компактный каталог фактических величин и экстремумов опубликованных точек.

    Не вычисляет рейтинг безопасности, общую нормировку запасов или интерполяцию.
    Минимум/максимум каждого векторного канала сохраняется отдельно.
    """
    rows, scenario, violations, success = trace_context(entity, plugins=plugins)
    view = telemetry_view(scenario, plugins)
    excluded = set(view.excluded_fields) if view else _COORDINATES
    fields, descriptions = {}, {}
    rejected_rows = 0
    for row in rows:
        if not _number(row.get("time_s")):
            rejected_rows += 1
            continue
        for field in row.keys() - excluded:
            if field not in descriptions:
                descriptions[field] = _description(field, scenario, view)
            time = row.get(descriptions[field]["time_field"])
            if not _number(time):
                continue
            time = float(time)
            for component, value in _samples(row, field):
                if field not in fields:
                    fields[field] = {**descriptions[field], "groups": {}, "model_status": set()}
                description = fields[field]
                key, metadata = _group(row, component, view)
                group = description["groups"].setdefault(key, {
                    **metadata,
                    "samples": 0, "minimum": value, "maximum": value,
                    "minimum_at_s": time, "maximum_at_s": time, "start_s": time, "end_s": time,
                    "below_zero_samples": 0,
                })
                group["samples"] += 1
                group["start_s"], group["end_s"] = min(group["start_s"], time), max(group["end_s"], time)
                if value < group["minimum"] or (value == group["minimum"] and time < group["minimum_at_s"]):
                    group["minimum"], group["minimum_at_s"] = value, time
                if value > group["maximum"] or (value == group["maximum"] and time < group["maximum_at_s"]):
                    group["maximum"], group["maximum_at_s"] = value, time
                if description["zero_limit"] and value < 0:
                    group["below_zero_samples"] += 1
                status_field = description.get("status_field")
                if status_field and isinstance(row.get(status_field), str):
                    description["model_status"].add(row[status_field])
    output = []
    for field in sorted(fields):
        description = fields[field]
        description["groups"] = sorted(description["groups"].values(), key=lambda g: g["label"])
        description["model_status"] = sorted(description["model_status"])
        output.append(description)
    return {"fields": output, "epoch_utc": getattr(scenario, "epoch_utc", None),
            "default_field": next((key for key in (view.preferred_fields if view else ()) if key in fields), output[0]["field"] if output else None),
            "scenario": getattr(scenario, "scenario", None), "twin_success": success,
            "rejected_rows": rejected_rows, "violations_total": len(violations),
            "violations": [v.to_dict() for v in violations[:100]]}


def telemetry_fields(entity, *, plugins=None, rows=None):
    """Discover displayable fields in a row stream without retaining samples or groups."""
    rows, scenario, _, _ = trace_context(entity, plugins=plugins, rows=rows)
    view = telemetry_view(scenario, plugins)
    excluded = set(view.excluded_fields) if view else _COORDINATES
    fields = {}
    for row in rows:
        if not _number(row.get('time_s')):
            continue
        for field in row.keys() - excluded - fields.keys():
            description = _description(field, scenario, view)
            if _number(row.get(description['time_field'])) and next(_samples(row, field), None) is not None:
                fields[field] = description
    return [fields[key] for key in sorted(fields)]


def telemetry_points(entity, field, *, plugins=None, rows=None, include_gaps=False):
    """Yield the same recorded points, labels and physical clocks used by telemetry_series."""
    rows, scenario, _, _ = trace_context(entity, plugins=plugins, rows=rows)
    view = telemetry_view(scenario, plugins)
    if field in (view.excluded_fields if view else _COORDINATES):
        raise PlannerError('PLOT_EMPTY', 'Поле не является числовым каналом', field=field)
    description = _description(field, scenario, view)
    def points():
        for row in rows:
            if not _number(row.get('time_s')):
                continue
            time = row.get(description['time_field'])
            if not _number(time):
                continue
            if include_gaps and field in row:
                raw = row[field]
                samples = enumerate(raw) if isinstance(raw, (list,tuple)) else [(None,raw)]
                for component, item in samples:
                    key, metadata = _group(row, component, view)
                    yield key, metadata, float(time), float(item) if _number(item) else None
            else:
                for component, value in _samples(row, field):
                    key, metadata = _group(row, component, view)
                    yield key, metadata, float(time), value
    return description, points()


def telemetry_series(entity, field=None, *, plugins=None):
    """Отдельные ряды для графика: конечные отсчёты без сглаживания и интерполяции."""
    if not field:
        field = telemetry_summary(entity, plugins=plugins)['default_field']
    if not field:
        raise PlannerError('PLOT_EMPTY', 'Нет числового ряда для выбранного поля')
    description, points = telemetry_points(entity, field, plugins=plugins)
    groups = {}
    for key, metadata, time, value in points:
        groups.setdefault(key, {'label':metadata['label'], 'points':[]})['points'].append((time, value))
    if not groups:
        raise PlannerError('PLOT_EMPTY','Нет числового ряда для выбранного поля', field=field)
    return description, [{'label':g['label'], 'points':sorted(g['points'])} for g in groups.values()]
