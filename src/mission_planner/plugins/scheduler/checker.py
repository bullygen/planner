"""L2: общие ограничения и проверка через явно переданный цифровой двойник.

Окна, ресурсы, цели и защищённое прошлое общие. Без явного twin остаются
штатные проверки известных сценариев; неизвестному сценарию динамическое
подтверждение без исполнителя не выдаётся.
"""

from mission_planner.domain import Violation
from mission_planner.domain.dynamics import checked_twin_result
from mission_planner.errors import PlannerError
from mission_planner.domain.plans import schedule_hash


def check_schedule(schedule, *, dynamics=False, twin=None, spacecraft_twin=None, revalidate_block_configuration=False,
                   allow_pending_calibration=False, allow_pending_controls=False, allow_pending_auxiliary=False):
    """Проверить структуру, окна, mutex, обязательные цели и доменные ограничения."""
    if twin is not None and spacecraft_twin is not None and twin is not spacecraft_twin:
        raise PlannerError('TWIN_BINDING_CONFLICT', 'Переданы разные исполнители динамики')
    selected_twin = (twin if twin is not None else spacecraft_twin
                     if schedule.scenario.scenario in {'spacecraft', 'svlbi'} else None)
    result = schedule.clone()
    from mission_planner.domain.routines import routine_allowed, validate_routine_bindings
    validate_routine_bindings(result)
    for key in ("dynamic_feedback", "feedback_schedule_hash", "momentum_dumps", "antenna_trace_hash", "dynamic_twin"):
        result.diagnostics.pop(key, None)
    errors = []
    scenario = result.scenario
    from mission_planner.domain.concurrent_resources import ConcurrentResources
    resource_policy = ConcurrentResources(scenario.config)
    if resource_policy.explicit and scenario.scenario in {'spacecraft', 'svlbi'}:
        from mission_planner.plugins.scheduler.spacecraft.spacecraft_parallel import validate_lanes
        validate_lanes(result.actions)
    if scenario.scenario == 'spacecraft':
        from mission_planner.scenarios.spacecraft.spacecraft_predicates import validate_predicate_bindings
        from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import validate_post_cryo
        try:
            validate_post_cryo(scenario.config)
            validate_predicate_bindings(scenario, result.goals.get_items(), result.blocks)
        except PlannerError as error:
            errors.append(Violation(name='observation-predicate', code=error.code, message=str(error)))
    if any(r.get('expression', {}).get('kind') == 'antenna_visit' for r in scenario.config.get('constraints', [])):
        from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import schedule_visit_violations
        errors.extend(schedule_visit_violations(result))
    if scenario.scenario == "antennaarray":
        from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
        execution_checkpoint(scenario)
    goals = {g.name: g for g in result.goals.get_items()}
    seen, activities = set(), {}
    fixed_names = {a["name"] for a in scenario.config.get("locked_actions", [])}

    def fail(code, message, action=None):
        """Стабильный structured violation для UI и последующей итерации."""
        errors.append(Violation(name=f"violation-{len(errors)}", code=code, message=message,
                                activity_ids=[action.name] if action else []))

    if scenario.scenario == "antennaarray":
        checkpoint = execution_checkpoint(scenario)
        if checkpoint and checkpoint["resume_s"] > scenario.horizon_s:
            fail("ANTENNA_RECOVERY_OUTSIDE_HORIZON", "Управляемое торможение заканчивается за горизонтом плана")

    for action in result.actions:
        if action.name in seen:
            fail("ACTION_DUPLICATE", "Повторное имя действия", action)
        seen.add(action.name)
        if action.start_s < scenario.config.get("past_until_s", 0) and action.name not in fixed_names:
            fail("LOCKED_PLAN", "Новое действие попало в зафиксированное прошлое", action)
        pending = False
        if allow_pending_auxiliary and scenario.scenario in {'spacecraft', 'svlbi'}:
            from mission_planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary
            from mission_planner.plugins.scheduler.spacecraft.spacecraft_parallel import validate_auxiliary
            pending = auxiliary(action)
            if pending:
                validate_auxiliary(action)
        if action.get_end_s() > scenario.horizon_s + 1e-8 and not pending:
            fail("HORIZON", "Действие выходит за горизонт", action)
        if abs(action.start_s / scenario.time_quantum_s - round(action.start_s / scenario.time_quantum_s)) > 1e-6:
            fail("TIME_GRID", "Начало действия не совпадает с временной сеткой", action)
        goal = goals.get(action.goal_id)
        if goal is None:
            fail("GOAL_UNKNOWN", "Действие не связано с зарегистрированной целью", action)
        else:
            activities.setdefault(goal.name, []).append(action)
            if action.parameters.get('routine_clock_origin_s', 0.) != goal.parameters.get('routine_clock_origin_s', 0.):
                fail('ROUTINE_CLOCK_MISMATCH', 'Действие и цель используют разные начала отсчёта процедуры', action)
            if not routine_allowed(goal, action.start_s, duration_s=action.duration_s, sandbox=scenario.sandbox):
                fail("ROUTINE_PRECONDITION", "Нарушено предусловие процедуры", action)
            if goal.target_id != action.target_id or goal.kind != action.kind:
                fail("GOAL_MISMATCH", "Действие не соответствует цели", action)
            if set(goal.resources) != set(action.resources) or len(action.resources) != len(set(action.resources)):
                fail("RESOURCE_MISMATCH", "Состав ресурсов не соответствует цели", action)
            if (resource_policy.demands(goal) != resource_policy.demands(action)
                    or resource_policy.action_class(goal) != resource_policy.action_class(action)):
                fail('RESOURCE_MISMATCH', 'Изменены потребление ресурсов или класс совместимости цели', action)
            if action.duration_s < goal.duration_s - 1e-8:
                fail("DURATION", "Наблюдение короче требуемой экспозиции", action)
            if goal.windows and not any(w.start_s <= action.start_s and action.get_end_s() <= w.end_s for w in goal.windows):
                fail("WINDOW", "Действие не помещается в разрешённое окно", action)
        if scenario.scenario == "antennaarray" and action.kind != 'receive':
            lower, upper = scenario.config["scan_duration_range_s"]
            if not lower <= action.duration_s <= upper:
                fail("DURATION", "Длительность scan вне заданного диапазона", action)
    for goal in goals.values():
        if not goal.optional and goal.name not in activities:
            fail("GOAL_MISSING", f"Не выполнена обязательная цель {goal.name}")
        if len(activities.get(goal.name, [])) > 1:
            fail("GOAL_DUPLICATE", f"Цель {goal.name} исполнена несколько раз")
    errors.extend(resource_policy.violations(result.actions))
    if scenario.scenario in {'spacecraft', 'svlbi'}:
        from mission_planner.plugins.twin.spacecraft.spacecraft_downlink import duplicate_groups
        try:
            duplicate_groups(result.actions, placed=True)
        except PlannerError as error:
            fail(error.code, str(error))
    precedence_count = 0
    result.diagnostics.pop('precedence_constraints', None)
    for constraint in scenario.config.get("constraints", []):
        if not scenario.sandbox and constraint.get("approval_state") != "released":
            fail("CONSTRAINT_UNRELEASED", "Production допускает только утверждённые ограничения")
        if constraint.get("kind") == "soft":
            continue
        kind = constraint.get("expression", {}).get("kind")
        if kind == "precedence":
            from mission_planner.domain.precedence import validate_precedence, precedence_satisfied
            try:
                expression = validate_precedence(constraint, goals, sandbox=scenario.sandbox)
                precedence_count += 1
                before, after = activities.get(expression["before"], []), activities.get(expression["after"], [])
                if after and (not before or not precedence_satisfied(expression, before[0].start_s,
                                                                     before[0].duration_s, after[0].start_s)):
                    fail("PRECEDENCE", "Нарушено предшествование")
            except PlannerError as error:
                fail(error.code, str(error))
        elif kind == "antenna_visit":
            continue  # Полная последовательность уже проверена выше, включая историю событий.
        elif kind == "formula":
            continue  # Общий контракт и явная область целей проверяются ниже.
        else:
            fail("CONSTRAINT_UNSUPPORTED", "Checker не поддерживает тип ограничения")
    from mission_planner.domain.formula_constraints import snapshot_formulas, block_formulas, formula_satisfied
    result.diagnostics.pop('formula_constraints', None)
    try:
        nested_formulas = block_formulas(scenario, result.blocks)  # preflight области/единиц/released
        formulas = snapshot_formulas(scenario, result.goals.get_items())
        by_goal = {action.goal_id: action for action in result.actions}
        for rule in formulas:
            for key in rule.goal_ids:
                action = by_goal.get(key)
                if action is not None and not formula_satisfied(rule, start_s=action.start_s,
                        duration_s=action.duration_s, parameters=action.parameters):
                    fail("CUSTOM_CONSTRAINT", "Нарушено заданное выражение: " + rule.reference, action)
        if formulas or nested_formulas:
            result.diagnostics['formula_constraints'] = {'schema_version': 'hard-formulas-1.0',
                'snapshot_rule_count': len(formulas), 'block_rule_count': len(nested_formulas)}
    except PlannerError as error:
        if error.code in ('COMPUTE_BUDGET_EXHAUSTED', 'CANCELLED'):
            raise
        fail(error.code, str(error))
    from mission_planner.domain.preferences import soft_preferences, preference_report
    result.diagnostics.pop("soft_constraints", None)
    try:
        preferences = soft_preferences(scenario, result.goals.get_items(), result.blocks)
        if preferences:
            result.diagnostics["soft_constraints"] = preference_report(preferences, result.actions)
    except PlannerError as error:
        if error.code in ('COMPUTE_BUDGET_EXHAUSTED', 'CANCELLED'):
            raise
        fail(error.code, str(error))
    locked = scenario.config.get("locked_actions", [])
    for saved in locked:
        actual = next((a for a in result.actions if a.name == saved["name"]), None)
        if actual is None or any(actual.to_dict().get(k) != v for k, v in saved.items() if k not in ("type", "provenance")):
            fail("LOCKED_PLAN", "Изменён зафиксированный блок")
    from mission_planner.domain.hierarchy import block_violations
    from mission_planner.domain.precedence import block_precedences
    try:
        nested_precedences = block_precedences(scenario, result.blocks)  # released, units и полные local IDs
        if precedence_count or nested_precedences:
            result.diagnostics['precedence_constraints'] = {'schema_version': 'hard-precedence-1.0',
                'snapshot_rule_count': precedence_count, 'block_rule_count': len(nested_precedences)}
    except PlannerError as error:
        fail(error.code, str(error))
    errors.extend(block_violations(result, revalidate_configuration=revalidate_block_configuration))
    if scenario.scenario == "spacecraft":
        from mission_planner.scenarios.spacecraft.spacecraft_calibration import calibration_violations
        errors.extend(calibration_violations(result, allow_pending=allow_pending_calibration))
    if scenario.scenario in ("spacecraft", "svlbi"):
        from mission_planner.scenarios.svlbi_sequence import sequence_violations
        errors.extend(sequence_violations(result, allow_pending=allow_pending_calibration))
        from mission_planner.scenarios.spacecraft.spacecraft_propulsion import propulsion_sequence_violations
        errors.extend(propulsion_sequence_violations(result, allow_pending=allow_pending_controls))
    if dynamics and selected_twin is None and scenario.scenario == "antennaarray" and not errors:
        from mission_planner.plugins.twin.antenna.antennaarray import antenna_trace
        extra, trace, _, _ = antenna_trace(result)
        errors.extend(extra)
        result.state_trace = trace
        if not extra:
            from mission_planner.storage.local_project_store import digest
            result.diagnostics["antenna_trace_hash"] = digest(trace)
    elif dynamics and not errors:
        if selected_twin is None and scenario.scenario in ('spacecraft', 'svlbi'):
            from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
            selected_twin = SoapTwin()
        if selected_twin is None:
            fail('TWIN_REQUIRED', 'Для динамической проверки этого сценария нужен явный цифровой двойник')
        else:
            _check_selected_twin(result, selected_twin, errors, fail)
    if dynamics and not errors and result.blocks:
        from mission_planner.domain.hierarchy import block_trace_violations
        reader = getattr(selected_twin, 'state_samples', None) if selected_twin is not None else None
        if callable(reader):
            samples = reader(scenario, result.state_trace)
        elif scenario.scenario == 'antennaarray':
            from mission_planner.physics.telemetry.telemetry_samples import antenna_state_samples
            samples = antenna_state_samples(scenario, result.state_trace)
        elif scenario.scenario in {'spacecraft', 'svlbi'}:
            from mission_planner.physics.telemetry.telemetry_samples import spacecraft_state_samples
            samples = spacecraft_state_samples(scenario, result.state_trace)
        else:
            samples = None
            fail('TWIN_STATE_READER_REQUIRED', 'Для проверки состояний блоков нужен state_samples выбранного двойника')
        if samples is not None:
            errors.extend(block_trace_violations(result, samples))
    result.diagnostics = dict(result.diagnostics, check_level="dynamics" if dynamics else "structure")
    if revalidate_block_configuration:
        result.diagnostics["block_contract_reuse"] = False
        if dynamics and not errors:
            from mission_planner.domain.hierarchy import configuration_hash, node_hash
            from mission_planner.storage.local_project_store import digest
            unsealed = result.clone()
            for placement in unsealed.blocks:
                placement.configuration_revalidation = {}
            evidence = {"configuration_hash": configuration_hash(result.scenario),
                        "schedule_hash": schedule_hash(unsealed), "telemetry_hash": digest(result.state_trace)}
            for placement in result.blocks:
                placement.configuration_revalidation = dict(evidence, node_hash=node_hash(placement.node), start_s=placement.start_s)
    result.status = "INFEASIBLE" if errors else "FEASIBLE"
    result.violations = errors
    result.checked_hash = None if errors else schedule_hash(result)
    return result


def _check_selected_twin(result, selected_twin, errors, fail):
    """Принять только ответ выбранной модели для неизменённого входного плана."""
    scenario = result.scenario
    simulate = getattr(selected_twin, 'simulate_nominal', None)
    if not callable(simulate):
        raise PlannerError('TWIN_CONTRACT_INVALID', 'Цифровой двойник должен предоставлять simulate_nominal')
    full_rollout = getattr(selected_twin, 'recheck_full_plan', simulate)
    if not callable(full_rollout):
        raise PlannerError('TWIN_CONTRACT_INVALID', 'recheck_full_plan должен быть вызываемым методом')
    identity = schedule_hash(result)
    # Модели получают структурно проверенный вход; динамическое подтверждение
    # публикуется только после настоящего расчёта и проверки его ответа.
    result.status, result.checked_hash = 'FEASIBLE', identity
    twin_result = checked_twin_result(full_rollout(result, scenario.seed), result, expected_hash=identity)
    errors.extend(twin_result.feedback.violations)
    if scenario.scenario in ('spacecraft', 'svlbi'):
        from mission_planner.plugins.twin.spacecraft.spacecraft_recovery import data_violations
        errors.extend(data_violations(twin_result))
    if not twin_result.success and not twin_result.feedback.violations:
        fail('TWIN_UNCONFIRMED', 'Цифровой двойник не подтвердил исполнение')
    result.state_trace = twin_result.telemetry
    saved_feedback = twin_result.feedback.to_dict()
    saved_feedback['resource_profiles'] = []
    spec = getattr(selected_twin, 'spec', None)
    description = (spec.to_dict() if callable(getattr(spec, 'to_dict', None)) else
                   {'implementation': type(selected_twin).__module__ + '.' + type(selected_twin).__qualname__})
    result.diagnostics.update(dynamic_feedback=saved_feedback, feedback_schedule_hash=identity,
                              dynamic_twin=description)
    if scenario.scenario in ('spacecraft', 'svlbi'):
        result.diagnostics['momentum_dumps'] = twin_result.final_state.get('momentum_dumps', [])
    if getattr(spec, 'capabilities', {}).get('state_trace_format') == 'antenna-drive-1.0' and not errors:
        from mission_planner.storage.local_project_store import digest
        result.diagnostics['antenna_trace_hash'] = digest(result.state_trace)
