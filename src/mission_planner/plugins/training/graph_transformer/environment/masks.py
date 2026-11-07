"""Внешние hard masks L2 для antennaarray/spacecraft/svlbi, вне нейросети.

Непроверенная дорогая динамика не объявляется допустимой физикой: mask означает
только отсутствие известного аналитического запрета. Все neural proposals
проходят GDS repair и полную L3 проверку. EOS разрешён после обязательных целей.
"""

import math

from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.plugins.scheduler.checker import check_schedule


def candidate_action(intent, goal, prefix, *, proposed_start_s=None, block_action=None):
    """Расположить на ближайшем разрешённом grid start без угадывания slew time."""
    selected = {a.goal_id: a for a in prefix}
    if goal.name in selected:
        return None
    predecessor_end = 0.
    for constraint in intent.scenario.config.get("constraints", []):
        expression = constraint["expression"]
        if constraint.get("kind") != "soft" and expression.get("kind") == "precedence" and expression["after"] == goal.name:
            previous = selected.get(expression["before"])
            if previous is None:
                return None
            predecessor_end = max(predecessor_end, previous.get_end_s() + expression.get("min_gap_s", 0.))
    start = max(max((a.get_end_s() for a in prefix), default=0.), predecessor_end,
                intent.scenario.config.get("past_until_s", 0.))
    quantum = intent.scenario.time_quantum_s
    if proposed_start_s is not None:
        start = max(start, proposed_start_s)
    windows = [(w.start_s, w.end_s) for w in goal.windows] or [(0., intent.scenario.horizon_s)]
    fixed = next((a for a in intent.scenario.config.get("locked_actions", []) if a["goal_id"] == goal.name), None)
    if fixed or block_action is not None:
        action = Action.from_dict(fixed) if fixed else block_action.clone()
        # Фиксированное размещение допускает параллельные действия. Проверку
        # mutex/capacity выполняет checker; порядок prefix — по времени старта.
        lower = max(max((a.start_s for a in prefix), default=0.), predecessor_end,
                    proposed_start_s if proposed_start_s is not None else 0.)
        if lower > action.start_s:
            return None
        return action
    for lower, upper in sorted(windows):
        trial = math.ceil(max(start, lower) / quantum - 1e-12) * quantum
        if trial + goal.duration_s <= min(upper, intent.scenario.horizon_s) + 1e-9:
            return Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                          start_s=trial, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
    return None


def hard_mask(intent, prefix, *, proposed_starts=None, dynamic_forbidden=(), plugins=None):
    """Внешний action contract выбранного прибора; decoder не выбирает физику."""
    from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
    return training_domain(intent.scenario.scenario, plugins=plugins).hard_mask(
        intent, prefix, proposed_starts=proposed_starts, dynamic_forbidden=dynamic_forbidden)


def builtin_hard_mask(intent, prefix, *, proposed_starts=None, dynamic_forbidden=()):
    """Проверить известные constraints и вернуть mask, размещения и diagnostics.

dynamic_forbidden — только результаты внешнего oracle для именно данного
prefix; сеть сама не добавляет туда низкую predicted probability.
"""
    goals = intent.goals.get_items()
    selected = {a.goal_id for a in prefix}
    scenario, optional_goals = intent.scenario.clone(), type(intent.goals).from_dict(intent.goals.to_dict())
    for goal in optional_goals.get_items():
        goal.optional = True  # future обязательность проверяется отдельно в EOS
    # Частичный prefix проверяется вместе с уже заданными размещениями блоков.
    # FREE содержимое здесь тоже даёт конкретное предложение исходного шаблона;
    # дальнейшее изменение принадлежит внешнему repair, с тем же контрактом.
    from mission_planner.domain.hierarchy import template_actions_at_placement
    templates = [action for placement in intent.blocks
                 for action in template_actions_at_placement(placement, scenario=scenario)]
    by_goal = {action.goal_id: action for action in templates}
    if len(by_goal) != len(templates):
        from mission_planner.errors import PlannerError
        raise PlannerError("BLOCK_CONTENT_CHANGED", "Цель принадлежит нескольким размещениям блоков")
    reserved = {a.name: a for a in templates}
    reserved.update({a["name"]: Action.from_dict(a) for a in scenario.config.get("locked_actions", [])})
    mask, actions, reasons = [], [], []
    sources = {s["source_id"]: s for s in scenario.config.get("sources", [])}
    for goal in goals:
        action = candidate_action(intent, goal, prefix, proposed_start_s=(proposed_starts or {}).get(goal.name),
                                  block_action=by_goal.get(goal.name))
        codes = []
        if action is None:
            codes.append("WINDOW_PRECEDENCE_OR_ALREADY_SELECTED")
        if goal.name in dynamic_forbidden:
            codes.append("KNOWN_DYNAMIC_VIOLATION")
        source = sources.get(goal.target_id)
        if source is not None and not source.get("enabled", True):
            codes.append("SOURCE_DISABLED")
        if action is not None and not codes:
            reservations = [a for a in reserved.values() if a.goal_id not in selected | {goal.name}]
            plan = ScheduleCandidate(name="policy-mask", scenario=scenario, goals=optional_goals,
                                     actions=[*prefix, action, *reservations], blocks=intent.blocks)
            checked = check_schedule(plan)
            codes.extend(v.code for v in checked.violations)
            if not codes and scenario.scenario == "antennaarray":
                from mission_planner.physics.antenna.antenna import available, visibility
                from mission_planner.physics.astrometry.geometry import eop_values
                stations = {s["station_id"]: s for s in scenario.config["stations"]}
                if source is None:
                    codes.append("SOURCE_UNAVAILABLE")
                else:
                    for resource in goal.resources:
                        station = stations.get(resource)
                        if station is None or not available(station, action.start_s, action.get_end_s()) or not visibility(
                                source, station, scenario.epoch_utc, action.start_s, action.get_end_s(), eop_values(scenario.config),
                                step_s=scenario.config.get("geometry_step_s", scenario.time_quantum_s), retain_samples=False)["visible"]:
                            codes.append("STATION_NOT_VISIBLE")
            elif not codes and scenario.scenario in ("spacecraft", "svlbi") and "resources" in scenario.config:
                from mission_planner.plugins.twin.spacecraft.spacecraft_resources import (
                    spacecraft_resource_trace,
                )
                plan.actions = [*prefix, action]
                plan.scenario = scenario.clone()
                plan.scenario.horizon_s = max(scenario.time_quantum_s, action.get_end_s())
                errors, _, _ = spacecraft_resource_trace(plan)
                codes.extend(v.code for v in errors)
        mask.append(not codes)
        actions.append(action)
        reasons.append(sorted(set(codes)))
    can_stop = all(goal.optional or goal.name in selected for goal in goals)
    stop_reasons = [] if can_stop else ["MANDATORY_GOALS_REMAIN"]
    if can_stop:
        complete = ScheduleCandidate(name="policy-eos", scenario=scenario, goals=intent.goals,
                                     actions=prefix, blocks=intent.blocks)
        # EOS не добавляет зарезервированные будущие действия к фактическому
        # prefix: пропущенный locked/block member обязан запретить завершение.
        stop_reasons = sorted({v.code for v in check_schedule(complete).violations})
    return {"mask": [*mask, can_stop and not stop_reasons], "actions": actions, "reasons": [*reasons, stop_reasons],
            "dynamic_validation": "required_external", "action_schema": "goal-order-1.0"}
