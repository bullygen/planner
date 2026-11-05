"""§38: измеренное исполнение и ресурсы, без общей физической модели для всех задач."""

import math

from mission_planner.physics.telemetry.telemetry_fields import ANTENNA_FIELDS
from mission_planner.physics.telemetry.telemetry_fields import SPACECRAFT_FIELDS
from mission_planner.physics.telemetry.telemetry_fields import spacecraft_field
from mission_planner.plugins.training.episodes import physical_components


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


class ExecutionAccumulator:
    """Компактные итоги потока планов; числитель и знаменатель всегда доступны."""

    def __init__(self):
        self.plans = self.fully_feasible = self.soap_attempts = self.soap_successes = 0
        self.completion_plans = 0
        self.completion_sum = 0.
        self.minimum_margins = {}

    def add(self, summary):
        self.plans += 1
        self.fully_feasible += bool(summary["fully_feasible"])
        soap = summary["final_soap_success"]
        self.soap_attempts += soap is not None
        self.soap_successes += soap is True
        completion = summary["completed_goal_fraction"]
        if completion is not None:
            self.completion_plans += 1
            self.completion_sum += completion
        for key, value in summary["minimum_margins"].items():
            # Сценарии не смешиваются, даже если случайно совпало имя поля.
            name = summary["scenario"] + ":" + key
            item = self.minimum_margins.setdefault(name, {**value, "plans": 0})
            item["plans"] += 1
            item["value"] = min(item["value"], value["value"])

    def result(self):
        return {"plans": self.plans, "fully_feasible_plans": self.fully_feasible,
                "fully_feasible_plan_rate": self.fully_feasible / self.plans if self.plans else None,
                "final_SOAP_success_rate": self.soap_successes / self.soap_attempts if self.soap_attempts else None,
                "final_SOAP_attempts": self.soap_attempts, "final_SOAP_successes": self.soap_successes,
                "completion_plans": self.completion_plans,
                "completed_goal_fraction_mean": self.completion_sum / self.completion_plans if self.completion_plans else None,
                "minimum_margins": self.minimum_margins,
                "scope": "descriptive; SOAP_rate_denominator_is_executed_SOAP_plans; margins_are_reported_L3_samples"}

    def merge(self, result):
        self.plans += result["plans"]
        self.fully_feasible += result["fully_feasible_plans"]
        self.soap_attempts += result["final_SOAP_attempts"]
        self.soap_successes += result["final_SOAP_successes"]
        self.completion_plans += result["completion_plans"]
        if result["completion_plans"]:
            self.completion_sum += result["completed_goal_fraction_mean"] * result["completion_plans"]
        for key, value in result["minimum_margins"].items():
            item = self.minimum_margins.setdefault(key, {**value, "plans": 0})
            item["plans"] += value["plans"]
            item["value"] = min(item["value"], value["value"])


def measured_outcomes(outcomes):
    accumulator = ExecutionAccumulator()
    for outcome in outcomes:
        if outcome.get("execution_summary") is not None:
            accumulator.add(outcome["execution_summary"])
        elif outcome.get("measured_execution") is not None:
            accumulator.merge(outcome["measured_execution"])
    return accumulator.result()


def search_flag(outcome, section, field):
    """Ранний отказ без diagnostics не доказывает fallback или использование NN."""
    search = outcome.get("search")
    detail = search.get(section) if isinstance(search, dict) else None
    value = detail.get(field) if isinstance(detail, dict) else None
    return value if type(value) is bool else None


def size_strata(records, methods):
    """Наблюдаемые результаты по N, без экстраполяции качества за диапазон данных."""
    groups = {}
    for record in records:
        key = (record["split"], record.get("n_goals"), record.get("n_nodes"))
        group = groups.setdefault(key, {"split": key[0], "n_goals": key[1], "n_nodes": key[2], "instances": 0,
                                       "methods": {method: {"successful": 0, "fallbacks": 0, "wall_s": 0., "objectives": {}} for method in methods}})
        group["instances"] += 1
        for method in methods:
            outcome, value = record[method], group["methods"][method]
            success = bool(outcome["front"]) and not outcome.get("false_feasible", 0) if "front" in outcome else bool(outcome.get("structural_feasible") and outcome.get("simulation_success") and outcome.get("objectives") is not None)
            value["successful"] += success
            value["fallbacks"] += bool(outcome.get("fallback")) or search_flag(outcome, "fallback", "used") is True
            value["wall_s"] += outcome["wall_s"]
            for name, metric in (outcome.get("objectives") or {}).items():
                if type(metric) not in (int, float) or not math.isfinite(metric):
                    continue
                stats = value["objectives"].setdefault(name, {"count": 0, "sum": 0., "minimum": metric, "maximum": metric})
                stats.update(count=stats["count"] + 1, sum=stats["sum"] + metric,
                             minimum=min(stats["minimum"], metric), maximum=max(stats["maximum"], metric))
    for group in groups.values():
        for value in group["methods"].values():
            value["success_fraction"] = value["successful"] / group["instances"]
            value["wall_mean_s"] = value.pop("wall_s") / group["instances"]
            for stats in value["objectives"].values():
                stats["mean"] = stats.pop("sum") / stats["count"]
    return list(groups.values())
