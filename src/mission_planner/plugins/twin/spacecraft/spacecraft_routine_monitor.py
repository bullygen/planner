"""L3 spacecraft/svlbi: отсечка пакетного прогноза по выходам SOAP и ресурсов.

Профили native команд не укорачиваются: это изменило бы траекторию до события.
После срабатывания публикуется только префикс, без выдуманной остановки или
checkpoint контроллера. Фактическая стоимость полного native вызова сохраняется.
"""

from copy import deepcopy
from bisect import bisect_left
from itertools import islice

from mission_planner.domain.routine_conditions import first_termination, has_runtime_conditions
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.routine_monitor import before_cut
from mission_planner.plugins.twin.routine_monitor import termination_violation


def initial_resources(schedule):
    """Начальные значения из уже проверенного входа ресурсного интегратора."""
    config = schedule.scenario.config["resources"]
    battery, storage = config["battery"], config["storage"]
    return {"time_s": 0., "battery_charge_ah": battery["initial_charge_ah"],
            "battery_reserve_margin_ah": battery["initial_charge_ah"] - battery["reserve_ah"],
            "storage_used_bytes": list(storage["initial_used_bytes"]),
            "memory_free_bytes": sum(capacity - used for capacity, used in zip(storage["capacity_bytes"], storage["initial_used_bytes"], strict=True)),
            "temperature_k": config.get("thermal", {}).get("initial_temperature_k"),
            "propellant_kg": config["initial_propellant_kg"]}


def monitor_spacecraft(schedule, result):
    """Проверить условия на реальных отсчётах и исключить всё после отсечки из L4."""
    if not has_runtime_conditions(schedule):
        return result
    initial = initial_resources(schedule)
    sources = {
        "soap_telemetry": [row for row in result.telemetry if row.get("table") == "telemetry"],
        "soap_ephemeris": [row for row in result.telemetry if row.get("table") == "ephemeris"],
        "spacecraft_resources": [initial, *result.feedback.resource_profiles],
    }
    # Сортируются ссылки на уже рассчитанные строки, без копии больших таблиц.
    for rows in sources.values():
        rows.sort(key=lambda row: row["time_s"])

    def samples(action, rule, entry_only):
        source = rule["expression"].get("state_source", "clock")
        if source not in ("clock", *sources):
            raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "SOAP twin не предоставляет этот источник состояния")
        rows = sources["soap_telemetry" if source == "clock" else source]
        begin = bisect_left(rows, action.start_s, key=lambda row: row["time_s"])
        for row in islice(rows, begin, None):
            if row["time_s"] >= action.get_end_s():
                break
            if row["time_s"] < action.start_s:
                continue
            yield {"time_s": row["time_s"], "values": row, "units": result.telemetry_units}
            if entry_only:
                break

    assessment = {}
    event = first_termination(schedule, samples, assessment=assessment)
    result.provenance['condition_assessment'] = assessment
    if event is None:
        return result
    at_s = event["time_s"]
    snapshots = {source: deepcopy(next((row for row in reversed(rows) if row["time_s"] <= at_s), {}))
                 for source, rows in sources.items()}
    # Ресурсная сетка может быть реже native output. Получаем её точное
    # состояние на отсечке тем же интегратором, без повторного SOAP.
    has_lineage = 'storage_lineage' in result.final_state.get('resources', {})
    if (snapshots["spacecraft_resources"].get("time_s") != at_s or has_lineage) and at_s > 0:
        from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
        prefix = schedule.clone()
        prefix.scenario.horizon_s = at_s
        prefix.actions = [a for a in prefix.actions if a.start_s < at_s]
        native = [row for row in result.telemetry if row.get("table") in ("telemetry", "ephemeris") and row["time_s"] <= at_s]
        _, _, state = spacecraft_resource_trace(prefix, native_telemetry=native,
            failed_downlinks=result.provenance.get('failed_downlinks', []))
        snapshots["spacecraft_resources"] = state
    missing = [key for key, row in snapshots.items() if row.get("time_s") != at_s]
    final = {"time_s": at_s, "routine_termination": dict(event), "state_samples": snapshots,
             "complete_at_boundary": not missing, "missing_at_boundary": missing,
             "resources": snapshots["spacecraft_resources"], "native_checkpoint": False}
    native, ephemeris = snapshots["soap_telemetry"], snapshots["soap_ephemeris"]
    if native.get("time_s") == at_s:
        if all(f"omega_{axis}" in native for axis in "xyz"):
            final["angular_velocity_body_rad_s"] = [native[f"omega_{axis}"] for axis in "xyz"]
        wheels = schedule.scenario.config["wheel_momentum_limits_nms"]
        if all(f"rw_{index+1}" in native for index in range(len(wheels))):
            final["wheel_momenta_nms"] = [native[f"rw_{index+1}"] for index in range(len(wheels))]
    if ephemeris.get("time_s") == at_s and all(f"quat_{axis}" in ephemeris for axis in "wxyz"):
        final["quaternion_wxyz"] = [ephemeris[f"quat_{axis}"] for axis in "wxyz"]
    result.success = False
    result.final_state = final
    result.executed_actions = [action for action in result.executed_actions if action.get_end_s() <= at_s]
    result.telemetry = [row for row in result.telemetry if before_cut(row, at_s)]
    result.feedback.resource_profiles = [row for row in result.feedback.resource_profiles if before_cut(row, at_s)]
    result.feedback.violations = [v for v in result.feedback.violations if not v.time_range or v.time_range[0] <= at_s]
    result.feedback.violations.append(termination_violation(event))
    result.provenance["routine_termination"] = dict(event, detection="native_output_grid", native_run_completed_before_detection=True)
    result.applicability.append("Условия процедур проверены на выходной сетке; между отсчётами порог не локализуется. Отсечка прогноза не означает торможение.")
    return result
