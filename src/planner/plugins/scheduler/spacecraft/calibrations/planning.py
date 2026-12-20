"""Один перебор назначений калибраторов для одиночной антенны КА и КРСДБ.

Допустимые пары и политики выбора различаются. Каждую комбинацию проверяют
GDS и L3, в том числе после изменения длительностей и автоматической разгрузки.
"""

import itertools
import math

from planner.domain import ScheduleCandidate, Violation
from planner.errors import PlannerError


def calibration_targets(intent, window=None):
    """Свободные пары пересматриваются вместе; locked/past пары сохраняются целиком."""
    if intent.snapshot.domain == "svlbi":
        from planner.plugins.scheduler.svlbi_calibration import calibration_targets as baseline_targets
        return baseline_targets(intent, window)
    locked = {a["goal_id"] for a in intent.snapshot.config.get("locked_actions", [])}
    omitted = set(intent.decisions.get("omit_goal_ids", []))
    targets = []
    goals = intent.goals.get_all()
    for goal in goals.values():
        if not goal.parameters.get("flag_is_calibration_needed") or goal.name in omitted:
            continue
        cal_id = goal.parameters.get("calibration_goal_id")
        if cal_id is not None:
            old = goals.get(cal_id) if isinstance(cal_id, str) else None
            if old is None or old.kind != "calibration" or old.parameters.get("calibrates_goal_id") != goal.name:
                raise PlannerError("CALIBRATION_ID_CONFLICT", "Укажите существующую калибровку этого наблюдения")
        if window and goal.name not in window.selected:
            if not cal_id:
                raise PlannerError("CALIBRATION_OUTSIDE_WINDOW", "Включите цель без калибровки в окно поиска")
            continue
        if window and cal_id and cal_id not in window.selected:
            # Отдельная ручная правка science не меняет сохранённую калибровку.
            # Для нового выбора источника пользователь выбирает оба члена пары.
            continue
        if goal.name in locked or cal_id in locked:
            continue
        targets.append(goal)
    return targets


def _bind_single_dish(bound, targets, combination, old_ids):
    """Свободные калибровки заменяются вместе с соответствующими наблюдениями."""
    omitted = set(bound.decisions.get("omit_goal_ids", []))
    replaced = {name: bound.goals.get(name) for name in old_ids}
    for key in old_ids:
        bound.goals.remove(key)
    added = []
    for original, option in zip(targets, combination, strict=True):
        goal = bound.goals.get(original.name)
        if option is None:
            omitted.add(goal.name)
            cal = replaced.get(goal.parameters.get("calibration_goal_id"))
            if cal is None:
                continue
            cal.optional = True
            omitted.add(cal.name)
        else:
            cal = option["goal"]
            goal.optional = False
            goal.parameters["calibration_goal_id"] = cal.name
        if bound.goals.has_item(cal.name):
            raise PlannerError("CALIBRATION_ID_CONFLICT", "Имя калибровочного действия уже используется")
        bound.goals.add(cal)
        added.append(cal.name)
    bound.decisions["omit_goal_ids"] = sorted(omitted)
    return added


def _restore_optional(intent, result, targets):
    """Вернуть исходную семантику optional и перепроверить связь пары без повтора SOAP."""
    from planner.plugins.scheduler.checker import check_schedule
    if "omit_goal_ids" in intent.decisions:
        result.repaired_decisions["omit_goal_ids"] = list(intent.decisions["omit_goal_ids"])
    else:
        result.repaired_decisions.pop("omit_goal_ids", None)
    for original in targets:
        goal = result.goals.get(original.name)
        goal.optional = original.optional
        cal_id = goal.parameters.get("calibration_goal_id")
        if cal_id:
            result.goals.get(cal_id).optional = original.optional
    if result.status == "FEASIBLE":
        checked = check_schedule(result)
        if checked.status != "FEASIBLE":
            return checked
        result.checked_hash = checked.checked_hash
    return result


def plan_calibrations(scheduler, intent, targets, *, window, revalidate_block_configuration):
    """Сравнить проверенные варианты по объявленному порядку критериев."""
    snapshot = intent.snapshot
    interferometry = snapshot.domain == "svlbi"
    if interferometry:
        from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_options
        from planner.plugins.scheduler.svlbi_calibration import bind_pair
    else:
        from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_options
    key = "svlbi_calibration" if interferometry else "calibration"
    config = snapshot.config.get(key, {})
    order = ["slew_s"] if interferometry else ["omitted_priority", "slew_s"]
    if config.get("selection_order") != order:
        raise PlannerError("CALIBRATION_SELECTION_REQUIRED", f"Задайте selection_order={order}")
    budget = config.get("max_combinations", None if interferometry else 32)
    if type(budget) is not int or not 1 <= budget <= 10000:
        raise PlannerError("COMPUTE_BUDGET", "max_combinations должен лежать в [1,10000]")
    old_ids = {g.parameters["calibration_goal_id"] for g in targets if g.parameters.get("calibration_goal_id")}
    choices, exclusions = [], {}
    for goal in targets:
        if interferometry:
            options, exclusions[goal.name] = calibration_options(snapshot, intent.goals, goal)
        else:
            options, exclusions[goal.name] = calibration_options(snapshot, goal)
            if goal.optional:
                options.append(None)
        choices.append(options)
    total = math.prod(len(options) for options in choices)
    attempts, best, best_key = [], None, None
    for combination in itertools.islice(itertools.product(*choices), budget):
        bound = intent.clone()
        selected = {g.name: option["source"]["source_id"] if option else None
                    for g, option in zip(targets, combination, strict=True)}
        if interferometry:
            for option in combination:
                bind_pair(bound.goals, option)
            added = []
        else:
            added = _bind_single_dish(bound, targets, combination, old_ids)
        local = window.for_candidate(bound, added=added) if window else None
        try:
            result = scheduler._schedule_assigned(bound, local, revalidate_block_configuration)
        except PlannerError as error:
            if error.code == "0478_GOAL_WINDOW_EMPTY":
                status = "REJECTED"
            elif interferometry and error.code == "0210_COMPUTE_BUDGET":
                status = "SEARCH_LIMIT"
            else:
                raise
            details = {"violations": [error.code]} if interferometry else {"reason": error.code}
            attempts.append({"selected": selected, "status": status, **details})
            continue
        if interferometry:
            details = {"probe_violations": result.diagnostics.get("physical_probe_violation_codes", [])}
        else:
            result = _restore_optional(intent, result, targets)
            included = old_ids | {a.goal_id for a in result.actions}
            details = {"omitted_priority": sum(g.priority for g in intent.goals.get_items()
                                               if g.optional and g.name not in included)}
        slew = sum(a.duration_s for a in result.actions if a.parameters.get("soap", {}).get("kind") == "slew")
        attempt = {"selected": selected, "status": result.status, "slew_s": slew,
                   "violations": [v.code for v in result.violations], **details}
        attempts.append(attempt)
        rank = tuple(attempt[field] for field in order)
        if result.status == "FEASIBLE" and (best is None or rank < best_key):
            best, best_key = result, rank
            if interferometry:
                best.diagnostics["svlbi_calibration_evidence"] = {
                    g.name: option["quality"] for g, option in zip(targets, combination, strict=True)}
    if best is None:
        limited = total > 0 if interferometry else len(attempts) < total
        failure = (Violation(name="svlbi-calibration-search", code="1356_SVLBI_CALIBRATION_SEARCH_UNCONFIRMED",
                             message="Не найдена подтверждённая калибровочная цепочка КРСДБ") if interferometry else
                   Violation(name="calibration-search", code="0192_CALIBRATION_SEARCH_UNCONFIRMED",
                             message="Поиск не дал подтверждённой калибровочной цепочки"))
        best = ScheduleCandidate(name=f"{key.replace('_', '-')}-{intent.name}", snapshot=snapshot.clone(),
            goals=intent.goals.clone(), blocks=[b.clone() for b in intent.blocks],
            actions=[a.clone() for a in window.preserved] if window else [],
            status="TIMEOUT" if limited else "INFEASIBLE", violations=[failure])
    best.diagnostics[key + "_selection"] = {"combinations": total, "attempts": attempts, "excluded": exclusions,
        "searched_all_assignments": len(attempts) == total, "global_optimum_proven": False,
        "selection_order": order, **({"max_combinations": budget} if interferometry else {})}
    return best
