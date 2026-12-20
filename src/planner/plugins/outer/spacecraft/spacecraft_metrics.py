"""L1 spacecraft/svlbi: сводка подтверждённого L3, без повторной физики.

Измерения, счётчики и заданные масштабы не складываются в научный балл.
Неполный прогноз не ранжируется как план с нулевыми затратами.
"""

import math

from planner.errors import PlannerError
from planner.physics.units import convert_value, metric_converter
from planner.plugins.twin.spacecraft.equipment.wheels import initial_wheel_momenta


UNITS = {
    "total_slew_time_s": "s", "dump_count": "1", "fuel_used_kg": "kg",
    "idle_time_s": "s", "calibration_time_s": "s", "calibration_transition_time_s": "s",
    "calibration_overhead_s": "s", "generated_bytes": "byte", "recorded_bytes": "byte",
    "downlinked_bytes": "byte", "downlinked_generated_fraction": "1",
    "downlink_a_bytes": "byte", "downlink_b_bytes": "byte",
    "downlink_input_bytes": "byte", "downlinked_input_fraction": "1",
    "terminal_memory_bytes": "byte", "minimum_battery_charge_ah": "A h",
    "maximum_wheel_momentum_fraction": "1", "minimum_normalized_resource_margin": "1",
    "minimum_battery_reserve_margin_ah": "A h", "minimum_memory_free_bytes": "byte",
    "minimum_propellant_reserve_margin_kg": "kg",
}
MARGINS = {key: UNITS[key] for key in ("minimum_battery_reserve_margin_ah",
    "minimum_memory_free_bytes", "minimum_propellant_reserve_margin_kg")}


def metric_units(snapshot):
    return UNITS | {f"minimum_wheel_{i+1}_margin_nms": "N m s"
                    for i in range(len(snapshot.config["wheel_momentum_limits_nms"]))}


def normalization(snapshot, *, units=None):
    """Положительные масштабы задаёт проект; нет весов по умолчанию."""
    specification = snapshot.config.get("resource_margin_normalization")
    if specification is None:
        return {}
    units = metric_units(snapshot) if units is None else units
    allowed = MARGINS.keys() | {key for key in units if key.startswith("minimum_wheel_")}
    if not isinstance(specification, dict) or not specification or set(specification) - allowed:
        raise PlannerError("MARGIN_NORMALIZATION_INVALID", "Задайте непустое отображение измеряемых запасов в масштабы")
    result = {}
    for key, spec in specification.items():
        if not isinstance(spec, dict) or set(spec) != {"value", "unit"}:
            raise PlannerError("MARGIN_NORMALIZATION_INVALID", "Масштаб требует value и unit", metric=key)
        scale = convert_value(spec["value"], spec["unit"], units[key], field=key)
        if scale <= 0:
            raise PlannerError("MARGIN_NORMALIZATION_INVALID", "Масштаб должен быть положительным", metric=key)
        result[key] = scale
    return result


def wheel_statistics(execution):
    """Пиковый |h| каждого маховика и сумма положительных приращений |h|.

    Начальное состояние и измерения приведены к Н·м·с. Пропущенный отсчёт
    или разрыв временной сетки оставляют обе оценки неизвестными.
    """
    snapshot = execution.schedule.snapshot
    payload = snapshot.config["soap_payload"]
    groups = payload["control_systems"]["reaction_wheels"]["parameters"]
    previous = [abs(value) for value in initial_wheel_momenta(groups)]
    if len(previous) != len(snapshot.config["wheel_momentum_limits_nms"]):
        raise PlannerError("PHYSICAL_INPUT_INVALID", "Начальные моменты и пределы маховиков не согласованы")
    maxima = previous.copy()
    fields = (f"rw_{i+1}" for i in range(len(previous)))
    converters = {field: metric_converter(execution.telemetry_units.get(field), "N m s", field=field) for field in fields}
    step = payload["simulation"]["output_step"]
    last, growth = None, 0.
    for row in execution.telemetry:
        if row.get("table") != "telemetry":
            continue
        time = row["time_s"]
        if (not 0 <= time <= snapshot.horizon_s or last is not None and time <= last
                or time - (last or 0.) > step + 1e-7):
            return None, None
        for i, (field, convert) in enumerate(converters.items()):
            if field not in row:
                return None, None
            value = abs(convert(row[field]))
            maxima[i] = max(maxima[i], value)
            growth += max(0., value - previous[i])
            previous[i] = value
        last = time
    if last is None or not math.isclose(last, snapshot.horizon_s, rel_tol=0., abs_tol=1e-7):
        return None, None
    return maxima, growth


def _duration(actions):
    """Мера объединения интервалов: одновременные команды не удваивают время."""
    total, end = 0., 0.
    for action in sorted(actions, key=lambda action: (action.start_s, action.name)):
        finish = action.get_end_s()
        total += max(0., finish - max(end, action.start_s))
        end = max(end, finish)
    return total


def summarize(execution):
    """O(число строк + сортировка действий), без копирования трассы L3."""
    snapshot = execution.schedule.snapshot
    if snapshot.domain not in {"spacecraft", "svlbi"}:
        raise PlannerError('2208_ENGINE_DOMAIN_MISMATCH', "Сводка ресурсов КА требует spacecraft/svlbi")
    units = metric_units(snapshot)
    scales = normalization(snapshot, units=units)
    values = dict.fromkeys(units)
    report = {"metrics": values, "metric_units": units,
              "provenance": {"scope": "complete_successful_L3", "normalization_scales": scales,
                             "normalization_units": {key: units[key] for key in scales}}}
    from planner.plugins.outer.spacecraft.spacecraft_programs import summarize as programs
    commands = programs(execution)
    values.update(commands['metrics'])
    units.update(commands['metric_units'])
    report['provenance']['command_completion'] = commands['provenance']
    if not execution.success:
        return report
    actions = execution.schedule.actions
    calibration = [a for a in actions if a.kind in {"calibration", "calibration_scan"}]
    support_ids = {a.parameters["service_goal_id"] for a in calibration if a.parameters.get("service_goal_id")}
    calibration.extend(a for a in actions if a.goal_id in support_ids)
    calibration_ids = {a.goal_id for a in calibration}
    # Вид пользовательской процедуры свободный; физическое вращение задаёт mapping SOAP.
    slews = [a for a in actions if a.parameters.get("soap", {}).get("kind") == "slew"]
    incoming = [a for a in slews if a.parameters.get("transition_to") in calibration_ids]
    values.update(total_slew_time_s=math.fsum(a.duration_s for a in slews),
                  dump_count=sum(a.kind == "momentum_dump" for a in actions),
                  idle_time_s=snapshot.horizon_s - _duration(a for a in actions if not a.parameters.get("generated_idle_hold")),
                  calibration_time_s=_duration(calibration), calibration_transition_time_s=_duration(incoming),
                  calibration_overhead_s=_duration([*calibration, *incoming]))
    resources = snapshot.config["resources"]
    battery, storage = resources["battery"], resources["storage"]
    charge = battery["initial_charge_ah"]
    free = math.fsum(c - used for c, used in zip(storage["capacity_bytes"], storage["initial_used_bytes"], strict=True))
    volumes = dict.fromkeys(('generated_bytes', 'recorded_bytes', 'downlink_a_bytes', 'downlink_b_bytes'), 0.)
    sent = 0.
    terminal = fuel = None
    previous, complete = 0., True
    counters = {}
    converters = {field: metric_converter(execution.telemetry_units.get(field), unit, field=field)
                  for field, unit in (("battery_charge_ah", "A h"), ("memory_free_bytes", "byte"),
                                      ("storage_used_bytes", "byte"), ("sent_bytes", "byte"), ("propellant_kg", "kg"))}
    for row in execution.feedback.resource_profiles:
        if (not math.isclose(row["start_s"], previous, abs_tol=1e-7, rel_tol=0)
                or not previous < row["time_s"] <= snapshot.horizon_s):
            complete = False
        previous = row["time_s"]
        charge = min(charge, converters["battery_charge_ah"](row["battery_charge_ah"]))
        free = min(free, converters["memory_free_bytes"](row["memory_free_bytes"]))
        terminal = math.fsum(converters["storage_used_bytes"](v) for v in row["storage_used_bytes"])
        sent += math.fsum(converters["sent_bytes"](v) for v in row["sent_bytes"])
        fuel = None if row.get("propellant_kg") is None else converters["propellant_kg"](row["propellant_kg"])
        # Отсутствие измерения не подтверждает нулевой объём.
        for field in volumes:
            if row.get(field) is None:
                volumes[field] = None
            else:
                if field not in counters:
                    counters[field] = metric_converter(execution.telemetry_units.get(field), "byte", field=field)
                delta = counters[field](row[field])
                if volumes[field] is not None:
                    volumes[field] += delta
    if complete and math.isclose(previous, snapshot.horizon_s, abs_tol=1e-7, rel_tol=0) and terminal is not None:
        generated = volumes['generated_bytes']
        input_bytes = None if generated is None else math.fsum(storage['initial_used_bytes']) + generated
        values.update(minimum_battery_charge_ah=charge, minimum_battery_reserve_margin_ah=charge-battery["reserve_ah"],
                      minimum_memory_free_bytes=free, terminal_memory_bytes=terminal,
                      **volumes, downlinked_bytes=sent, downlink_input_bytes=input_bytes,
                      downlinked_input_fraction=sent/input_bytes if input_bytes is not None and input_bytes > 0 else None,
                      downlinked_generated_fraction=sent/generated if generated is not None and generated > 0 else None,
                      fuel_used_kg=None if fuel is None else resources["initial_propellant_kg"]-fuel,
                      minimum_propellant_reserve_margin_kg=None if fuel is None else fuel-resources["propellant_reserve_kg"])
        report['provenance']['downlink_denominator'] = 'initial_used_bytes + generated_bytes; duplicates counted once'
    limits = snapshot.config["wheel_momentum_limits_nms"]
    maxima, _ = wheel_statistics(execution)
    if maxima is not None:
        values["maximum_wheel_momentum_fraction"] = max((h/limit for h, limit in zip(maxima, limits, strict=True)), default=None)
        values.update({f"minimum_wheel_{i+1}_margin_nms": limit-h for i, (h, limit) in enumerate(zip(maxima, limits, strict=True))})
    if scales and all(values[key] is not None for key in scales):
        values["minimum_normalized_resource_margin"] = min(values[key]/scale for key, scale in scales.items())
    return report
