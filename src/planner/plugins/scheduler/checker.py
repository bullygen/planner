"""L2: общие ограничения и проверка через явно переданный цифровой двойник.

Окна, ресурсы, цели и защищённое прошлое общие. Без явного twin остаются
штатные проверки известных сценариев; неизвестному сценарию динамическое
подтверждение без исполнителя не выдаётся.
"""

from functools import partial

from planner.domain import Violation
from planner.domain.simulation.dynamics import checked_twin_result
from planner.errors import PlannerError
from planner.domain.plans import schedule_hash


def resolve_twin(twin, spacecraft_twin, scenario):
    """Явный twin применим ко всем моделям, spacecraft_twin только к КА."""
    if twin is not None and spacecraft_twin is not None and twin is not spacecraft_twin:
        raise PlannerError('TWIN_BINDING_CONFLICT', 'Переданы разные исполнители динамики')
    return twin if twin is not None else spacecraft_twin if scenario in ('spacecraft', 'svlbi') else None


def check_schedule(schedule, *, dynamics=False, twin=None, spacecraft_twin=None, revalidate_block_configuration=False,
                   allow_pending_calibration=False, allow_pending_controls=False, allow_pending_auxiliary=False):
    """Проверить структуру, окна, mutex, обязательные цели и доменные ограничения."""
    selected_twin = resolve_twin(twin, spacecraft_twin, schedule.scenario.scenario)
    result = schedule.clone()
    scenario = result.scenario
    errors = inspect_structure(result, revalidate_block_configuration=revalidate_block_configuration,
        allow_pending_calibration=allow_pending_calibration, allow_pending_controls=allow_pending_controls,
        allow_pending_auxiliary=allow_pending_auxiliary)
    fail = partial(_fail, errors)
    if dynamics and not errors:
        from planner.plugins.twin import checking_twin
        with checking_twin(scenario, selected_twin) as model:
            if model is None:
                fail('1599_TWIN_REQUIRED', 'Для динамической проверки этого сценария нужен явный цифровой двойник')
            else:
                _check_selected_twin(result, model, errors, fail)
    result.diagnostics = dict(result.diagnostics, check_level="dynamics" if dynamics else "structure")
    if revalidate_block_configuration:
        result.diagnostics["block_contract_reuse"] = False
        if dynamics and not errors and result.blocks:
            from planner.domain.hierarchy import configuration_hash, node_hash
            from planner.storage.local_project_store import digest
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


def _fail(errors, code, message, action=None):
    errors.append(Violation(name=f"violation-{len(errors)}", code=code, message=message,
                            activity_ids=[action.name] if action else []))


def inspect_structure(result, *, revalidate_block_configuration=False, allow_pending_calibration=False,
                      allow_pending_controls=False, allow_pending_auxiliary=False, _draft_rules=None):
    """Update L2 diagnostics on an isolated draft without sealing it or invoking L3."""
    from planner.domain.simulation.routines import routine_allowed, validate_routine_bindings
    validate_routine_bindings(result)
    for key in ("dynamic_feedback", "feedback_schedule_hash", "momentum_dumps", "antenna_trace_hash", "dynamic_twin",
                "precedence_constraints", "formula_constraints", "soft_constraints"):
        result.diagnostics.pop(key, None)
    errors = []
    scenario = result.scenario
    goals = result.goals.get_all()
    from planner.domain.plans.concurrent_resources import ConcurrentResources
    resource_policy = ConcurrentResources(scenario.config)
    if resource_policy.explicit and scenario.scenario in {'spacecraft', 'svlbi'}:
        from planner.plugins.scheduler.spacecraft.program.parallel import validate_lanes
        validate_lanes(result.actions)
    if scenario.scenario == 'spacecraft':
        from planner.plugins.scheduler.spacecraft.program.predicates import validate_predicate_bindings
        try:
            validate_predicate_bindings(scenario, goals.values(), result.blocks)
        except PlannerError as error:
            errors.append(Violation(name='observation-predicate', code=error.code, message=str(error)))
    if any(r.get('expression', {}).get('kind') == 'antenna_visit' for r in scenario.config.get('constraints', [])):
        from planner.plugins.scheduler.antenna.antenna_visit_rules import schedule_visit_violations
        errors.extend(schedule_visit_violations(result))

    fail = partial(_fail, errors)
    if scenario.scenario == "antennaarray":
        from planner.plugins.twin.antenna.tracking.execution import execution_checkpoint
        checkpoint = execution_checkpoint(scenario)
        if checkpoint and checkpoint["resume_s"] > scenario.horizon_s:
            fail("0063_ANTENNA_RECOVERY_OUTSIDE_HORIZON", "Управляемое торможение заканчивается за горизонтом плана")

    by_name, activities = {}, {}
    locked = scenario.config.get("locked_actions", [])
    fixed_names = {a["name"] for a in locked}
    for action in result.actions:
        if action.name in by_name:
            fail("0005_ACTION_DUPLICATE", "Повторное имя действия", action)
        else:
            by_name[action.name] = action
        if action.start_s < scenario.config.get("past_until_s", 0) and action.name not in fixed_names:
            fail("0646_LOCKED_PLAN", "Новое действие попало в зафиксированное прошлое", action)
        pending = False
        if allow_pending_auxiliary and scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.program.parallel import auxiliary, validate_auxiliary
            pending = auxiliary(action)
            if pending:
                validate_auxiliary(action)
        if action.get_end_s() > scenario.horizon_s + 1e-8 and not pending:
            fail("0485_HORIZON", "Действие выходит за горизонт", action)
        if abs(action.start_s / scenario.time_quantum_s - round(action.start_s / scenario.time_quantum_s)) > 1e-6:
            fail("1504_TIME_GRID", "Начало действия не совпадает с временной сеткой", action)
        goal = goals.get(action.goal_id)
        if goal is None:
            fail("0477_GOAL_UNKNOWN", "Действие не связано с зарегистрированной целью", action)
        else:
            activities.setdefault(goal.name, []).append(action)
            if action.parameters.get('routine_clock_origin_s', 0.) != goal.parameters.get('routine_clock_origin_s', 0.):
                fail('1073_ROUTINE_CLOCK_MISMATCH', 'Действие и цель используют разные начала отсчёта процедуры', action)
            if not routine_allowed(goal, action.start_s, duration_s=action.duration_s, sandbox=scenario.sandbox):
                fail("1087_ROUTINE_PRECONDITION", "Нарушено предусловие процедуры", action)
            if goal.target_id != action.target_id or goal.kind != action.kind:
                fail("0474_GOAL_MISMATCH", "Действие не соответствует цели", action)
            if set(goal.resources) != set(action.resources) or len(action.resources) != len(set(action.resources)):
                fail("1036_RESOURCE_MISMATCH", "Состав ресурсов не соответствует цели", action)
            if (resource_policy.demands(goal) != resource_policy.demands(action)
                    or resource_policy.action_class(goal) != resource_policy.action_class(action)):
                fail('1036_RESOURCE_MISMATCH', 'Изменены потребление ресурсов или класс совместимости цели', action)
            if action.duration_s < goal.duration_s - 1e-8:
                fail("0354_DURATION", "Наблюдение короче требуемой экспозиции", action)
            if goal.windows and not any(w.start_s <= action.start_s and action.get_end_s() <= w.end_s for w in goal.windows):
                fail("1634_WINDOW", "Действие не помещается в разрешённое окно", action)
        if scenario.scenario == "antennaarray" and action.kind != 'receive':
            lower, upper = scenario.config["scan_duration_range_s"]
            if not lower <= action.duration_s <= upper:
                fail("0354_DURATION", "Длительность scan вне заданного диапазона", action)
    for goal in goals.values():
        if not goal.optional and goal.name not in activities:
            fail("0475_GOAL_MISSING", f"Не выполнена обязательная цель {goal.name}")
        if len(activities.get(goal.name, [])) > 1:
            fail("0473_GOAL_DUPLICATE", f"Цель {goal.name} исполнена несколько раз")
    errors.extend(resource_policy.violations(result.actions))
    if scenario.scenario in {'spacecraft', 'svlbi'}:
        from planner.plugins.twin.spacecraft.radio.downlink import duplicate_groups
        try:
            duplicate_groups(result.actions, placed=True)
        except PlannerError as error:
            fail(error.code, str(error))
    precedence_count = 0
    for constraint in scenario.config.get("constraints", []):
        if not scenario.sandbox and constraint.get("approval_state") != "released":
            fail("0229_CONSTRAINT_UNRELEASED", "Production допускает только утверждённые ограничения")
        if constraint.get("kind") == "soft":
            continue
        kind = constraint.get("expression", {}).get("kind")
        if kind == "precedence":
            from planner.domain.precedence import validate_precedence, precedence_satisfied
            try:
                expression = validate_precedence(constraint, goals, sandbox=scenario.sandbox)
                precedence_count += 1
                before, after = activities.get(expression["before"], []), activities.get(expression["after"], [])
                if after and (not before or not precedence_satisfied(expression, before[0].start_s,
                                                                     before[0].duration_s, after[0].start_s)):
                    fail("0911_PRECEDENCE", "Нарушено предшествование")
                    errors[-1].activity_ids = [a.name for a in before + after]
            except PlannerError as error:
                fail(error.code, str(error))
        elif kind not in ("antenna_visit", "formula"):
            fail("0230_CONSTRAINT_UNSUPPORTED", "Checker не поддерживает тип ограничения")

    def bind(function, *args):
        if _draft_rules is None:
            return function(scenario, *args)
        if function not in _draft_rules:
            _draft_rules[function] = function(scenario, *args)
        return _draft_rules[function]

    from planner.domain.formula_constraints import snapshot_formulas, block_formulas, formula_satisfied
    try:
        nested_formulas = bind(block_formulas, result.blocks)  # preflight области/единиц/released
        formulas = bind(snapshot_formulas, goals.values())
        for rule in formulas:
            for key in rule.goal_ids:
                if key not in activities:
                    continue
                action = activities[key][-1]
                if not formula_satisfied(rule, start_s=action.start_s,
                        duration_s=action.duration_s, parameters=action.parameters):
                    fail("0240_CUSTOM_CONSTRAINT", "Нарушено заданное выражение: " + rule.reference, action)
        if formulas or nested_formulas:
            result.diagnostics['formula_constraints'] = {'schema_version': 'hard-formulas-1.0',
                'snapshot_rule_count': len(formulas), 'block_rule_count': len(nested_formulas)}
    except PlannerError as error:
        if error.code in ('0212_COMPUTE_BUDGET_EXHAUSTED', '0196_CANCELLED'):
            raise
        fail(error.code, str(error))
    from planner.domain.preferences import soft_preferences, preference_report
    try:
        preferences = bind(soft_preferences, goals.values(), result.blocks)
        if preferences:
            result.diagnostics["soft_constraints"] = preference_report(preferences, result.actions)
    except PlannerError as error:
        if error.code in ('0212_COMPUTE_BUDGET_EXHAUSTED', '0196_CANCELLED'):
            raise
        fail(error.code, str(error))
    for saved in locked:
        action = by_name.get(saved["name"])
        actual = action.to_dict() if action is not None else None
        if actual is None or any(actual.get(k) != v for k, v in saved.items() if k not in ("type", "provenance")):
            fail("0646_LOCKED_PLAN", "Изменён зафиксированный блок")
    from planner.domain.hierarchy import block_violations
    from planner.domain.precedence import block_precedences
    try:
        nested_precedences = bind(block_precedences, result.blocks)  # released, units и полные local IDs
        if precedence_count or nested_precedences:
            result.diagnostics['precedence_constraints'] = {'schema_version': 'hard-precedence-1.0',
                'snapshot_rule_count': precedence_count, 'block_rule_count': len(nested_precedences)}
    except PlannerError as error:
        fail(error.code, str(error))
    errors.extend(block_violations(result, revalidate_configuration=revalidate_block_configuration))
    if scenario.scenario == "spacecraft":
        from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_violations
        errors.extend(calibration_violations(result, allow_pending=allow_pending_calibration))
    if scenario.scenario in ("spacecraft", "svlbi"):
        from planner.plugins.scheduler.spacecraft.observation_sequence import sequence_violations
        errors.extend(sequence_violations(result, allow_pending=allow_pending_calibration))
        from planner.plugins.scheduler.spacecraft.propulsion_actions import propulsion_sequence_violations
        errors.extend(propulsion_sequence_violations(result, allow_pending=allow_pending_controls))
    return errors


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
        from planner.plugins.twin.spacecraft.faults.recovery import data_violations
        errors.extend(data_violations(twin_result))
    if not twin_result.success and not twin_result.feedback.violations:
        fail('1603_TWIN_UNCONFIRMED', 'Цифровой двойник не подтвердил исполнение')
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
        from planner.storage.local_project_store import digest
        # Для L4 двойник возвращает весь сеанс. Состояние после остановки задаёт checkpoint.
        if checkpoint := scenario.config.get('antenna_execution'):
            result.state_trace = [row for row in result.state_trace if row['time_s'] >= checkpoint['resume_s']]
        result.diagnostics['antenna_trace_hash'] = digest(result.state_trace)
    if not errors and result.blocks:
        from planner.domain.hierarchy import block_trace_violations
        reader = getattr(selected_twin, 'state_samples', None)
        if callable(reader):
            samples = reader(scenario, result.state_trace)
        elif scenario.scenario == 'antennaarray':
            from planner.physics.telemetry.telemetry_samples import antenna_state_samples
            samples = antenna_state_samples(scenario, result.state_trace)
        elif scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.physics.telemetry.telemetry_samples import spacecraft_state_samples
            samples = spacecraft_state_samples(scenario, result.state_trace)
        else:
            samples = None
            fail('1602_TWIN_STATE_READER_REQUIRED', 'Для проверки состояний блоков нужен state_samples выбранного двойника')
        if samples is not None:
            errors.extend(block_trace_violations(result, samples))
