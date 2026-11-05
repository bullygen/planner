"""Общий L2 antennaarray/spacecraft/svlbi: окна после L1 и полный replay L3.

Годовая программа остаётся в MissionAllocation. ScheduleCandidate содержит
только проверяемый prefix до конца текущего окна, без фиктивного выполнения
будущих обязательных целей и без переноса эпохи/начального состояния SOAP.
Spacecraft задаёт годовой MILP; svlbi — окна фиксированного сеанса в outer/svlbi.py.
Антенная сеть задаёт своё назначение в outer/antenna.py и использует только
общий перенос prefix. SOAP-контракты и управление моментом относятся к КА.
"""

from copy import deepcopy

from mission_planner.domain import (Action, DynamicConstraintFeedback, Goals, MissionProgress,
                                   ScheduleCandidate, TimeWindow, Violation)
from mission_planner.domain.hierarchy import configuration_hash, flatten_node, template_actions_at_placement
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.domain.mission import allocation_hash
from mission_planner.plugins.scheduler.checker import check_schedule


def _control_constraints(previous):
    """Сохранить выведенные L2 ограничения связанной dump/stabilize пары."""
    if previous is None:
        return []
    rules = [deepcopy(c) for c in previous.scenario.config.get("constraints", []) if c.get("generated_momentum_dump")]
    goals = {g.name: g for g in previous.goals.get_items()}
    for rule in rules:
        expression = rule.get("expression", {})
        dump, stabilize = goals.get(expression.get("before")), goals.get(expression.get("after"))
        if (dump is None or stabilize is None or dump.kind != "momentum_dump" or stabilize.kind != "stabilize_after_dump"
                or not dump.parameters.get("generated_momentum_dump") or not stabilize.parameters.get("generated_momentum_dump")
                or dump.parameters.get("stabilization_goal_id") != stabilize.name or stabilize.parameters.get("dump_goal_id") != dump.name
                or expression != {"kind": "precedence", "before": dump.name, "after": stabilize.name, "min_gap_s": 0., "max_gap_s": 0.}
                or rule.get("kind", "hard") != "hard"):
            raise PlannerError("MISSION_PROGRESS_INVALID", "Производное ограничение разгрузки расходится с сохранённой парой")
    return rules


def _fixed_prefix(allocation, end_s, previous):
    """Материализовать точные records внешних frozen blocks; gaps остаются idle."""
    intent = allocation.intent
    blocks = [b.clone() for b in previous.blocks] if previous else []
    actions = [a.clone() for a in previous.actions] if previous else []
    goals = previous.goals.clone() if previous else Goals(name="mission-prefix-goals")
    past = previous.scenario.horizon_s if previous else 0.
    for action in actions:
        action.locked = True
    names = {b.name for b in blocks}
    sessions = intent.scenario.config.get("fixed_svlbi_sessions", [])
    for session in sessions:
        if session["start_s"] >= end_s:
            continue
        matching = [p for p in intent.blocks if p.node.provenance.get("fixed_session_id") == session["session_id"]]
        if len(matching) != 1:
            raise PlannerError("FIXED_SESSION_UNMATERIALIZED", "Перед уточнением окна нужен реальный frozen блок прошедшего КРСДБ сеанса",
                               session_id=session["session_id"])
        placement = matching[0]
        span = max(a.get_end_s() for a in flatten_node(placement.node))
        if (placement.start_s < session["start_s"] or placement.start_s + span > session["end_s"]
                or placement.node.mode not in ("FROZEN", "REFERENCE")):
            raise PlannerError("FIXED_SESSION_INVALID", "Блок должен быть frozen и целиком лежать в согласованном внешнем окне")
    for placement in intent.blocks:
        if placement.name in names:
            continue
        relative = flatten_node(placement.node)
        stop = placement.start_s + max(a.get_end_s() for a in relative)
        if placement.start_s >= end_s:
            continue
        if stop > end_s or placement.start_s < past or placement.node.mode not in ("FROZEN", "REFERENCE"):
            raise PlannerError("MISSION_FIXED_BLOCK_INVALID", "Блок пересекает границу уточнения, прошлое или не зафиксирован")
        for action in template_actions_at_placement(placement, scenario=intent.scenario):
            if action.name in {a.name for a in actions} or action.goal_id in {g.name for g in goals.get_items()}:
                raise PlannerError("MISSION_FIXED_BLOCK_INVALID", "Повторное действие или цель фиксированного блока")
            actions.append(action)
            goals.add(intent.goals.get(action.goal_id).clone())
        blocks.append(placement.clone()); names.add(placement.name)
    return actions, goals, blocks, past


def refine_next_window(allocation, scheduler, twin, *, progress=None):
    """Уточнить одно следующее окно; неудача сохраняет последний хороший prefix."""
    if allocation.status != "ALLOCATED" or allocation.summary.get("allocation_hash") != allocation_hash(allocation):
        raise PlannerError("MISSION_ALLOCATION_INVALID", "Сначала рассчитайте неизменённое назначение программы")
    caps = scheduler.spec.capabilities
    if not all(caps.get(k) for k in ("local_window", "local_quantum", "block_configuration_revalidation")):
        raise PlannerError("ENGINE_CAPABILITY_MISSING", "Нужен физический scheduler с отдельной сеткой окна и проверкой блоков")
    current = progress.clone() if progress is not None else MissionProgress(name="mission-progress", allocation=allocation.clone())
    expected_hash = allocation.summary["allocation_hash"]
    if current.allocation.summary.get("allocation_hash") != expected_hash or allocation_hash(current.allocation) != expected_hash:
        raise PlannerError("MISSION_ALLOCATION_INVALID", "Продолжение относится к другому назначению")
    ordered = allocation.windows
    done = current.processed_window_ids
    if done != [w["window_id"] for w in ordered[:len(done)]]:
        raise PlannerError("MISSION_PROGRESS_INVALID", "Окна должны уточняться в хронологическом порядке")
    if len(done) == len(ordered):
        return current
    window = ordered[len(done)]
    previous = current.schedule
    controls = _control_constraints(previous)
    expected_scenario = allocation.intent.scenario.clone()
    existing_rules = expected_scenario.config.get("constraints", [])
    controls = [rule for rule in controls if rule not in existing_rules]
    if controls:
        expected_scenario.config["constraints"] = [*existing_rules, *controls]
    from mission_planner.domain.formula_constraints import snapshot_formulas, project_snapshot_constraints
    from mission_planner.domain.preferences import soft_preferences
    from mission_planner.domain.precedence import snapshot_precedences
    # Проверить полную область до удаления будущих целей. Управления предыдущего
    # окна имеют свои производные правила, поэтому входят в общий набор ID.
    full_goals = {g.name: g for g in allocation.intent.goals.get_items()}
    if previous is not None:
        full_goals.update({g.name: g for g in previous.goals.get_items() if g.name not in full_goals})
    context_goals = list(full_goals.values())
    snapshot_formulas(expected_scenario, context_goals)
    snapshot_precedences(expected_scenario, context_goals)
    soft_preferences(expected_scenario, context_goals)
    if expected_scenario.scenario == 'spacecraft':
        from mission_planner.scenarios.spacecraft.spacecraft_predicates import retain_predicate_context
        from mission_planner.scenarios.spacecraft.spacecraft_predicates import validate_predicate_bindings
        validate_predicate_bindings(allocation.intent.scenario, allocation.intent.goals.get_items(), allocation.intent.blocks)
        retain_predicate_context(expected_scenario, allocation.intent.goals.get_items())
    if previous is not None:
        previous_context = expected_scenario.clone()
        if 'constraints' in previous_context.config:
            previous_context.config['constraints'] = project_snapshot_constraints(
                previous_context.config['constraints'], {g.name for g in previous.goals.get_items()})
        require_checked(previous)
        if (previous.diagnostics.get("check_level") != "dynamics" or previous.scenario.horizon_s > window["start_s"]
                or configuration_hash(previous.scenario) != configuration_hash(previous_context)):
            raise PlannerError("MISSION_PROGRESS_INVALID", "Исходный prefix требует совместимой физической проверки")
    elif allocation.intent.scenario.config.get("past_until_s", 0.):
        raise PlannerError("MISSION_PROGRESS_INVALID", "Программа с прошлым требует сохранённого проверенного prefix")
    actions, goals, blocks, past = _fixed_prefix(allocation, window["end_s"], previous)
    selected = allocation.assignments[window["window_id"]]
    group_goals = {g for group in allocation.groups for g in group["goal_ids"]}
    group_for_goal = {g: group for group in allocation.groups for g in group["goal_ids"]}
    for goal_id in selected:
        goal = allocation.intent.goals.get(goal_id).clone()
        if allocation.intent.scenario.scenario in ("spacecraft", "svlbi") and (
                goal.parameters.get("physical_contract_pending") or "soap" not in goal.parameters):
            raise PlannerError("OBSERVATION_CONTRACT_MISSING", "До уточнения окна заполните физический контракт цели", goal_id=goal_id)
        intersections = [(max(w.start_s, window["start_s"]), min(w.end_s, window["end_s"])) for w in goal.windows]
        if not goal.windows:
            intersections = [(window["start_s"], window["end_s"])]
        goal.windows = [TimeWindow(name=f"{window['window_id']}-{i}", start_s=a, end_s=b)
                        for i, (a, b) in enumerate(intersections) if b - a >= goal.duration_s]
        if not goal.windows:
            raise PlannerError("MISSION_ALLOCATION_INVALID", "Назначенная цель не помещается в окно")
        if goal_id in group_goals:
            goal.optional = False  # выбранная неделимая группа проверяется полностью
            if goal.kind == "spectral_survey":
                group_id = group_for_goal[goal_id]["group_id"]
                if goal.parameters.get("survey_id", group_id) != group_id:
                    raise PlannerError("SURVEY_GROUP_INVALID", "survey_id цели расходится с группой программы")
                goal.parameters["survey_id"] = group_id
        goals.add(goal)
        preferred = allocation.intent.decisions.get("preferred_starts_s", {}).get(goal_id)
        if preferred is not None:
            if not window["start_s"] <= preferred <= window["end_s"] - goal.duration_s:
                raise PlannerError("MISSION_INITIAL_START_INVALID", "Начальное приближение цели выходит за назначенное окно")
            actions.append(Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                start_s=preferred, duration_s=goal.duration_s, resources=goal.resources, parameters=deepcopy(goal.parameters)))
    scenario = expected_scenario
    if 'constraints' in scenario.config:
        scenario.config['constraints'] = project_snapshot_constraints(scenario.config['constraints'], {g.name for g in goals.get_items()})
    scenario.horizon_s = window["end_s"]
    scenario.config.update(past_until_s=past, locked_actions=[a.to_dict() for a in actions if a.locked])
    candidate = ScheduleCandidate(name=f"campaign-{window['window_id']}", scenario=scenario, actions=actions,
                                   goals=goals, blocks=blocks, repaired_decisions=deepcopy(allocation.intent.decisions))
    candidate.repaired_decisions["refinement_scope"] = {
        "full_horizon_s": allocation.intent.scenario.horizon_s, "window_s": [window["start_s"], window["end_s"]]}
    if selected:
        attempt = scheduler.repair(candidate, DynamicConstraintFeedback(name="campaign"),
            window_s=[window["start_s"], window["end_s"]], goal_ids=selected, quantum_s=window["quantum_s"],
            revalidate_block_configuration=True)
    else:
        management = scenario.config.get("momentum_management", {})
        grid = management.get("start_grid_s", [])
        choices = allocation.intent.decisions.get("dump_start_indices", [])
        if any(type(i) is int and 0 <= i < len(grid) and window["start_s"] <= grid[i] < window["end_s"] for i in choices):
            raise PlannerError("MISSION_ALLOCATION_INVALID", "Запрос разгрузки требует планируемых целей в окне; пустое окно выполняет только проверку")
        attempt = check_schedule(candidate, dynamics=True, spacecraft_twin=twin, revalidate_block_configuration=True)
    # Это контекст одного вызова L2, а не переменная L1 или требование к
    # последующему ручному repair с другими границами.
    attempt.repaired_decisions.pop("refinement_scope", None)
    if attempt.status == "FEASIBLE":
        for group in allocation.groups:
            members = set(group["goal_ids"])
            if not members <= set(selected):
                continue
            actions = [a for a in attempt.actions if a.goal_id in members or a.parameters.get("transition_to") in members]
            if not actions:
                continue
            begin, end = min(a.start_s for a in actions), max(a.get_end_s() for a in actions)
            member_names = {a.name for a in actions}
            interleaved = any(a.name not in member_names and a.start_s < end and begin < a.get_end_s() for a in attempt.actions)
            if (end - begin < group["minimum_span_s"] - 1e-8
                    or end - begin > group.get("maximum_span_s", window["end_s"] - window["start_s"]) + 1e-8 or interleaved):
                attempt.violations.append(Violation(name=f"group-{group['group_id']}", code="MISSION_GROUP_NOT_CONFIRMED",
                    message="Группа не достигла заданной длительности либо прерывается внешним действием",
                    activity_ids=sorted(member_names), observed=end - begin,
                    limit={"minimum_span_s": group["minimum_span_s"], "maximum_span_s": group.get("maximum_span_s")}))
                attempt.status, attempt.checked_hash = "INFEASIBLE", None
    entry = {"window_id": window["window_id"], "status": attempt.status, "attempted_until_s": attempt.scenario.horizon_s,
             "validated_until_s": attempt.scenario.horizon_s if attempt.status == "FEASIBLE" else previous.scenario.horizon_s if previous else 0.,
             "planning_quantum_s": window["quantum_s"], "gds_grid_cells": attempt.diagnostics.get("gds_grid_cells", 0),
             "assigned_goal_ids": list(selected), "scheduled_goal_ids": [a.goal_id for a in attempt.actions if a.goal_id in selected],
             "violations": [v.to_dict() for v in attempt.violations]}
    for key in ("svlbi_calibration_selection", "svlbi_calibration_evidence", "momentum_search", "native_prefix_evaluations"):
        if key in attempt.diagnostics:
            entry[key] = deepcopy(attempt.diagnostics[key])
    current.last_attempt = attempt.clone()
    current.history = [*current.history, entry]
    if attempt.status == "FEASIBLE":
        current.schedule = attempt
        current.processed_window_ids = [*done, window["window_id"]]
        current.status = "REFINED" if len(current.processed_window_ids) == len(ordered) else "PARTIAL"
    else:
        current.status = "REPAIR_REQUIRED"
    current.provenance = {"allocation_hash": expected_hash, "parent_progress": progress.name if progress else None,
                          "history_mode": "full-prefix-replay", "mission_horizon_s": allocation.intent.scenario.horizon_s,
                          "validated_until_s": current.schedule.scenario.horizon_s if current.schedule is not None else 0.}
    return current
