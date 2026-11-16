"""L2 КРСДБ: выбор калибраторов через GDS и полный SOAP replay.

Single Dish использует соседний calibration.py; antennaarray не зависит
ни от одного из этих планировщиков калибровки космического телескопа.
"""

import itertools
import math

from mission_planner.domain import ScheduleCandidate, Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.interferometry_calibration import calibration_options


def calibration_targets(intent, window=None):
    """Переназначать свободные калибровки и явно связанное с ними обслуживание."""
    if intent.scenario.scenario != "svlbi":
        return []
    fixed = {a["goal_id"] for a in intent.scenario.config.get("locked_actions", [])}
    targets = []
    for goal in intent.goals.get_items():
        if goal.kind != "calibration_scan" or not (goal.parameters.get("calibration_request")
                or intent.scenario.config.get("svlbi_calibration") or not intent.scenario.sandbox):
            continue
        pair = {goal.name}
        if goal.parameters.get("service_goal_id") is not None:
            pair.add(goal.parameters["service_goal_id"])
        if pair & fixed or window and not pair <= window.selected:
            continue
        targets.append(goal)
    return targets


def plan_calibrations(scheduler, intent, *, window=None, revalidate_block_configuration=False):
    """Явная политика min slew_s среди подтверждённых вариантов, без proxy угла."""
    from mission_planner.plugins.scheduler.window import PlanningWindow

    config = intent.scenario.config.get("svlbi_calibration", {})
    if config.get("selection_order") != ["slew_s"]:
        raise PlannerError("CALIBRATION_SELECTION_REQUIRED", "КРСДБ: задайте selection_order: ['slew_s']")
    budget = config.get("max_combinations")
    if type(budget) is not int or not 1 <= budget <= 10000:
        raise PlannerError("COMPUTE_BUDGET", "Задайте max_combinations в [1,10000]")
    targets = calibration_targets(intent, window)
    choices, excluded = [], {}
    for goal in targets:
        options, excluded[goal.name] = calibration_options(intent.scenario, intent.goals, goal)
        choices.append(options)
    total = math.prod(len(c) for c in choices)
    attempts, best, best_key = [], None, None
    for combination in itertools.islice(itertools.product(*choices), budget):
        bound = intent.clone()
        selected, evidence = {}, {}
        for original, option in zip(targets, combination):
            # Коллекция сохраняет ID и пользовательские связи при замене.
            for key in ("goal", "service"):
                replacement = option[key]
                if replacement is None:
                    continue
                current = bound.goals.get(replacement.name)
                current.target_id, current.duration_s = replacement.target_id, replacement.duration_s
                current.parameters, current.windows = replacement.parameters, replacement.windows
            selected[original.name] = option["source"]["source_id"]
            evidence[original.name] = option["quality"]
        local = window
        if window:
            source = window.source.clone()
            source.scenario, source.goals = bound.scenario.clone(), bound.goals.clone()
            local = PlanningWindow.prepare(source, window.start_s, window.end_s,
                goal_ids=sorted(window.selected), quantum_s=window.quantum_s)
        try:
            result = scheduler.plan(bound, window=local, revalidate_block_configuration=revalidate_block_configuration,
                                    _calibration_choices_bound=True)
        except PlannerError as error:
            if error.code not in {"GOAL_WINDOW_EMPTY", "COMPUTE_BUDGET"}:
                raise
            attempts.append({"selected": selected, "status": "SEARCH_LIMIT" if error.code == "COMPUTE_BUDGET" else "REJECTED",
                             "violations": [error.code]})
            continue
        slew = sum(a.duration_s for a in result.actions if a.parameters.get("soap", {}).get("kind") == "slew")
        attempts.append({"selected": selected, "status": result.status, "slew_s": slew,
                         "violations": [v.code for v in result.violations],
                         "probe_violations": result.diagnostics.get("physical_probe_violation_codes", [])})
        if result.status == "FEASIBLE" and (best is None or slew < best_key):
            best, best_key = result, slew
            best.diagnostics["svlbi_calibration_evidence"] = evidence
    if best is None:
        best = ScheduleCandidate(name=f"svlbi-calibration-{intent.name}", scenario=intent.scenario.clone(), goals=intent.goals.clone(),
            blocks=[b.clone() for b in intent.blocks], actions=[a.clone() for a in window.preserved] if window else [],
            status="TIMEOUT" if total else "INFEASIBLE", violations=[Violation(name="svlbi-calibration-search",
                code="SVLBI_CALIBRATION_SEARCH_UNCONFIRMED", message="Не найдена подтверждённая калибровочная цепочка КРСДБ")])
    best.diagnostics["svlbi_calibration_selection"] = {"combinations": total, "attempts": attempts, "excluded": excluded,
        "searched_all_assignments": len(attempts) == total, "global_optimum_proven": False,
        "selection_order": config["selection_order"], "max_combinations": budget}
    return best
