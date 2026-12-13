"""Проверка готового расписания через L3 и L4 для сравнения планировщиков."""

import math
from copy import copy

from planner.domain.mission.objectives import objective_units
from planner.operations.workflow import configured_science, objective_values
from planner.plugins.training.core.storage import publish_json
from planner.physics.telemetry.telemetry_fields import (
    ANTENNA_FIELDS,
    SPACECRAFT_FIELDS,
    spacecraft_field,
)


def physical_components(value, path=""):
    """Развернуть полученный вектор ресурсов/state, сохраняя имена и индексы компонент."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from physical_components(item, path + "." + key if path else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from physical_components(item, path + f"[{index}]")
    elif isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        yield path, float(value)


def execution_summary(plan, execution, *, requested_goal_ids=None):
    """Один проход по L3; разнородные единицы/станции не складываются в score."""
    scenario = plan.scenario.scenario
    fields = dict(ANTENNA_FIELDS if scenario == "antennaarray" else SPACECRAFT_FIELDS if scenario in ("spacecraft", "svlbi") else {})
    if scenario in ("spacecraft", "svlbi"):
        for constraint in plan.scenario.config.get("orientation", {}).get("shield_face_constraints", []):
            fields[f"shield_{constraint['name']}_margin_deg"] = ("Запас угла грани экрана", "°")
    goals = set(requested_goal_ids) if requested_goal_ids is not None else {
        goal.name for goal in plan.goals.get_items() if not goal.parameters.get("generated_transition")}
    result = {"scenario": scenario, "requested_goals": len(goals), "completed_goals": 0,
              "completed_goal_fraction": None if not goals else 0.,
              "fully_feasible": False, "final_soap_success": None,
              "trajectory": {}, "minimum_margins": {}, "final_state": {},
              "scope": "reported_L3_samples; no_continuous_extrema_or_unreported_consumption_inferred"}
    if execution is None:
        result["unavailable_reason"] = "no_L3_execution"
        return result
    completed = goals & {action.goal_id for action in execution.executed_actions}
    result.update(completed_goals=len(completed), completed_goal_fraction=len(completed) / len(goals) if goals else None,
                  fully_feasible=plan.status == "FEASIBLE" and execution.success)
    engine = execution.provenance.get("engine", {})
    if hasattr(engine, "to_dict"):
        engine = engine.to_dict()
    if scenario in ("spacecraft", "svlbi") and engine.get("plugin_id") == "soap":
        result["final_soap_success"] = execution.success
    for row in execution.telemetry:
        group = "station:" + row["station_id"] if "station_id" in row else str(row.get("component", row.get("record_type", "state")))
        if row.get("table"):
            group += ":table:" + str(row["table"])
        for key in row:
            description = fields.get(key)
            if description is None and scenario in ("spacecraft", "svlbi"):
                description = spacecraft_field(key)
            if description is None:
                continue
            _, unit = description
            for component, value in physical_components(row.get(key), key):
                name = group + ":" + component
                item = result["trajectory"].setdefault(name, {"field": component, "group": group, "unit": unit,
                    "count": 0, "minimum": value, "maximum": value, "first": value, "last": value})
                item.update(count=item["count"] + 1, minimum=min(item["minimum"], value), maximum=max(item["maximum"], value), last=value)
                # Поля margins и свободная память объявлены самим L3;
                # новые пределы и интегралы расхода здесь не создаются.
                if "_margin_" in key or key == "memory_free_bytes":
                    result["minimum_margins"][name] = {"value": item["minimum"], "unit": unit}
    for path, value in physical_components(execution.final_state):
        key = path.rsplit(".", 1)[-1].split("[", 1)[0]
        description = fields.get(key)
        if description is None and scenario in ("spacecraft", "svlbi"):
            description = spacecraft_field(key)
        result["final_state"][path] = {"value": value, "unit": description[1] if description else None}
    return result


def evaluate_plan(planner, plan, seed, twin=None, *, requested_goal_ids=None):
    """Исполнить готовый план один раз. Сохранить измерения и ошибки каждого этапа."""
    output = {"structural_feasible": plan.status == "FEASIBLE", "simulation_success": None,
              "objectives": None, "plan_ref": publish_json(planner, "benchmark-plan", plan.to_dict()).to_dict(),
              "violations": [v.to_dict() for v in plan.violations], "gds": plan.diagnostics.get("gds_counters")}
    execution = None
    if output["structural_feasible"]:
        if twin is None:
            twin = planner.registry.resolve("twin", plan.scenario)
        try:
            execution = twin.simulate_nominal(plan, seed)
        except Exception as error:
            if planner.control is not None:
                planner.control()
            output.update(error_stage="L3", error=str(error))
    output["execution_summary"] = execution_summary(plan, execution, requested_goal_ids=requested_goal_ids)
    if not output["structural_feasible"] or "error_stage" in output:
        return output
    output["simulation_success"] = execution.success
    output["violations"] += [v.to_dict() for v in execution.feedback.violations]
    output["execution_ref"] = publish_json(planner, "benchmark-execution", execution.to_dict()).to_dict()
    if not execution.success:
        return output
    from planner.runtime.engines.science import run_science
    try:
        observation, scientific = configured_science(planner.registry, plan.scenario)
        science = (run_science(scientific, 'infer', run_science(observation, 'generate', execution, seed=seed))
                   if scientific is not None else None)
    except Exception as error:
        if planner.control is not None:
            planner.control()
        return {**output,'error_stage':'L4','error':str(error)}
    if science is not None:
        output["science_metrics"] = science.metrics
        output['science_ref'] = publish_json(planner, 'benchmark-science', science.to_dict()).to_dict()
        status = getattr(scientific, 'evaluation_status', lambda scenario, result: {})(plan.scenario, science)
        if status.get('feasibility_reason'):
            output['science_status'] = status
            return output
    robustness = {}
    if plan.scenario.config.get("robustness"):
        from planner.runtime.fidelity import assess_configuration
        registry = copy(planner.registry)
        registry.engines = registry.engines | {("twin", twin.spec.plugin_id): twin}
        robustness = assess_configuration(plan, registry, plan.scenario.config["robustness"], control=planner.control)
        output["robustness_ref"] = publish_json(planner, "benchmark-robustness", robustness).to_dict()
    output["objectives"] = objective_values(plan, science, execution, robustness,
                                             observation=observation, plugins=planner.registry.application_plugins())
    output["objective_units"] = objective_units(plan.scenario)
    return output
