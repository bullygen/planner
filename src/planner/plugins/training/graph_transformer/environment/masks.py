"""Внешние hard masks L2 для antennaarray/spacecraft/svlbi, вне нейросети.

Непроверенная дорогая динамика не объявляется допустимой физикой: mask означает
только отсутствие известного аналитического запрета. Все neural proposals
проходят GDS repair и полную L3 проверку. EOS разрешён после обязательных целей.
"""

import math

from planner.domain import Action, ScheduleCandidate


def hard_mask(intent, prefix, *, proposed_starts=None, dynamic_forbidden=(), plugins=None):
    """Внешний action contract выбранного прибора; decoder не выбирает физику."""
    from planner.plugins.training.graph_transformer.environment.registry import training_domain
    return training_domain(intent.snapshot.domain, plugins=plugins).hard_mask(
        intent, prefix, proposed_starts=proposed_starts, dynamic_forbidden=dynamic_forbidden)


def builtin_hard_mask(intent, prefix, *, proposed_starts=None, dynamic_forbidden=()):
    """Проверить известные constraints и вернуть mask, размещения и diagnostics.

dynamic_forbidden — только результаты внешнего oracle для именно данного
prefix; сеть сама не добавляет туда низкую predicted probability.
"""
    from planner.plugins.scheduler.checker import check_schedule
    goals = intent.goals.get_items()
    selected = {a.goal_id: a for a in prefix}
    snapshot, optional_goals = intent.snapshot.clone(), type(intent.goals).from_dict(intent.goals.to_dict())
    for goal in optional_goals.get_items():
        goal.optional = True  # future обязательность проверяется отдельно в EOS
    # Частичный prefix проверяется вместе с уже заданными размещениями блоков.
    # FREE содержимое здесь тоже даёт конкретное предложение исходного шаблона;
    # дальнейшее изменение принадлежит внешнему repair, с тем же контрактом.
    from planner.domain.hierarchy import template_actions_at_placement
    templates = [action for placement in intent.blocks
                 for action in template_actions_at_placement(placement, snapshot=snapshot)]
    by_goal = {action.goal_id: action for action in templates}
    if len(by_goal) != len(templates):
        from planner.errors import PlannerError
        raise PlannerError("BLOCK_CONTENT_CHANGED", "Цель принадлежит нескольким размещениям блоков")
    reserved = {a.name: a for a in templates}
    fixed = {}
    for value in snapshot.config.get("locked_actions", []):
        action = Action.from_dict(value)
        reserved[action.name] = action
        fixed.setdefault(action.goal_id, action)
    reservations = [a for a in reserved.values() if a.goal_id not in selected]
    # Жёсткие предшественники и занятые интервалы одинаковы для всех кандидатов.
    earliest = {goal.name: 0. for goal in goals if goal.name not in selected}
    for constraint in snapshot.config.get("constraints", []):
        expression = constraint["expression"]
        if constraint.get("kind") == "soft" or expression.get("kind") != "precedence":
            continue
        after = expression["after"]
        if after in earliest:
            previous = selected.get(expression["before"])
            if previous is None:
                del earliest[after]
            else:
                earliest[after] = max(earliest[after], previous.get_end_s() + expression.get("min_gap_s", 0.))
    last_start = max((a.start_s for a in prefix), default=0.)
    free = max(max((a.get_end_s() for a in prefix), default=0.), snapshot.config.get("past_until_s", 0.))
    quantum = snapshot.time_quantum_s
    mask, actions, reasons = [], [], []
    sources = {s["source_id"]: s for s in snapshot.config.get("sources", [])}
    for goal in goals:
        action = None
        if goal.name in earliest:
            proposed = (proposed_starts or {}).get(goal.name)
            start = max(earliest[goal.name], proposed if proposed is not None else 0.)
            placement = fixed.get(goal.name, by_goal.get(goal.name))
            if placement is not None:
                # Параллельное размещение разрешено по времени старта, mutex и capacity проверит checker.
                if max(last_start, start) <= placement.start_s:
                    action = placement.clone()
            else:
                windows = [(w.start_s, w.end_s) for w in goal.windows] or [(0., snapshot.horizon_s)]
                for lower, upper in sorted(windows):
                    trial = math.ceil(max(free, start, lower) / quantum - 1e-12) * quantum
                    if trial + goal.duration_s <= min(upper, snapshot.horizon_s) + 1e-9:
                        action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                                        start_s=trial, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
                        break
        codes = []
        if action is None:
            codes.append("1638_WINDOW_PRECEDENCE_OR_ALREADY_SELECTED")
        if goal.name in dynamic_forbidden:
            codes.append("0560_KNOWN_DYNAMIC_VIOLATION")
        source = sources.get(goal.target_id)
        if source is not None and not source.get("enabled", True):
            codes.append("1258_SOURCE_DISABLED")
        if action is not None and not codes:
            others = [a for a in reservations if a.goal_id != goal.name]
            plan = ScheduleCandidate(name="policy-mask", snapshot=snapshot, goals=optional_goals,
                                     actions=[*prefix, action, *others], blocks=intent.blocks)
            checked = check_schedule(plan)
            codes.extend(v.code for v in checked.violations)
            if not codes and snapshot.domain == "antennaarray":
                from planner.physics.antenna.antenna import available, visibility
                from planner.physics.astrometry.geometry import eop_values
                stations = {s["station_id"]: s for s in snapshot.config["stations"]}
                if source is None:
                    codes.append("1300_SOURCE_UNAVAILABLE")
                else:
                    for resource in goal.resources:
                        station = stations.get(resource)
                        if station is None or not available(station, action.start_s, action.get_end_s()) or not visibility(
                                source, station, snapshot.epoch_utc, action.start_s, action.get_end_s(), eop_values(snapshot.config),
                                step_s=snapshot.config.get("geometry_step_s", snapshot.time_quantum_s), retain_samples=False)["visible"]:
                            codes.append("1320_STATION_NOT_VISIBLE")
            elif not codes and snapshot.domain in ("spacecraft", "svlbi") and "resources" in snapshot.config:
                from planner.plugins.twin.spacecraft.spacecraft_resources import (
                    spacecraft_resource_trace,
                )
                plan.actions = [*prefix, action]
                plan.set({'snapshot': snapshot.clone()})
                plan.snapshot.horizon_s = max(snapshot.time_quantum_s, action.get_end_s())
                errors, _, _ = spacecraft_resource_trace(plan)
                codes.extend(v.code for v in errors)
        mask.append(not codes)
        actions.append(action)
        reasons.append(sorted(set(codes)))
    can_stop = all(goal.optional or goal.name in selected for goal in goals)
    stop_reasons = [] if can_stop else ["0653_MANDATORY_GOALS_REMAIN"]
    if can_stop:
        complete = ScheduleCandidate(name="policy-eos", snapshot=snapshot, goals=intent.goals,
                                     actions=prefix, blocks=intent.blocks)
        # EOS не добавляет зарезервированные будущие действия к фактическому
        # prefix: пропущенный locked/block member обязан запретить завершение.
        stop_reasons = sorted({v.code for v in check_schedule(complete).violations})
    return {"mask": [*mask, can_stop and not stop_reasons], "actions": actions, "reasons": [*reasons, stop_reasons],
            "dynamic_validation": "required_external", "action_schema": "goal-order-1.0"}
