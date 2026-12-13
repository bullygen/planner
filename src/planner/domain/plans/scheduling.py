"""Контракт ответа внешнего планировщика, общий для предметных областей."""
from planner.domain.models import Action, ScheduleCandidate
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError


def fixed_actions(source):
    """Protected records are part of the task even without a starting schedule."""
    config = source.scenario.config
    baseline = getattr(source, 'initial_schedule', source)
    past = config.get('past_until_s', 0.)
    fixed = {a.name:a.to_dict() for a in baseline.actions if a.locked or a.start_s < past} if baseline else {}
    for row in config.get('locked_actions', []):
        action = Action.from_dict(row).to_dict()
        if fixed.setdefault(action['name'], action) != action:
            raise PlannerError('LOCKED_PLAN', 'Противоречащие записи защищённого действия')
    return fixed


def _check_input(source, result, windows, derived, durations):
    """Compare with the caller's input, never with the solver's working copy."""
    from planner.domain.formula_constraints import project_snapshot_constraints
    fixed = fixed_actions(source)
    if fixed:
        actual = {a.name:a.to_dict() for a in result.actions if a.name in fixed}
        retained = fixed_actions(result)
        if actual != fixed or any(retained.get(key) != row for key, row in fixed.items()):
            raise PlannerError('SCHEDULER_PROTECTED_CHANGED', 'L2 изменил прошлое или закреплённое действие')
    before, after = source.scenario.to_dict(), result.scenario.to_dict()
    goals = result.goals.get_all()
    program = 'system_program' in source.scenario.provenance
    if windows:
        # The previous window becomes the protected prefix. Only an unsuccessful run can stop early.
        horizon = after['horizon_s']
        ends = [0., *(w['end_s'] for w in windows)]
        if horizon in ends[1:] and ends[-1] == before['horizon_s']:
            before['config']['past_until_s'] = ends[ends.index(horizon)-1]
            if result.status != 'FEASIBLE':
                before['horizon_s'] = horizon
            if 'constraints' in before['config']:
                before['config']['constraints'] = project_snapshot_constraints(before['config']['constraints'], goals)
    for scene in (before, after):
        config = scene['config']
        config.pop('locked_actions', None)
        rules = config.pop('constraints', [])
        if not program:
            config['constraints'] = [r for r in rules if not r.get('generated_momentum_dump')]
    if before != after:
        raise PlannerError('SCHEDULER_CONTEXT_CHANGED', 'L2 должен решать исходную физическую задачу')
    if program:  # record_program_result verified the original named rules and goals.
        return
    locked = {a['goal_id']:a for a in fixed.values()}
    for goal in source.goals.get_items():
        found = goals.get(goal.name)
        if found is not None and (goal.priority != found.priority or goal.kind != found.kind):
            raise PlannerError('SCHEDULER_GOALS_CHANGED', 'L2 изменил приоритет или вид цели')
        if goal.name in derived or found is None and windows and result.status != 'FEASIBLE':
            continue
        if found is None:
            raise PlannerError('SCHEDULER_GOALS_CHANGED', 'L2 удалил исходную цель')
        expected, actual = goal.to_dict(), found.to_dict()
        if windows and found.windows and all(not goal.windows or any(
                w.start_s <= v.start_s and v.end_s <= w.end_s for w in goal.windows) for v in found.windows):
            expected['windows'] = actual['windows']
        elif goal.name in locked and len(found.windows) == 1:
            action, window = locked[goal.name], found.windows[0]
            if (window.start_s, window.end_s) == (action['start_s'], action['start_s'] + action['duration_s']):
                expected['windows'] = actual['windows']
        if goal.name in durations and found.duration_s == max(goal.duration_s, durations[goal.name]):
            expected['duration_s'] = found.duration_s
        if goal.parameters.get('flag_is_calibration_needed') and 'calibration_goal_id' in found.parameters:
            expected['parameters']['calibration_goal_id'] = found.parameters['calibration_goal_id']
        if expected != actual:
            raise PlannerError('SCHEDULER_GOALS_CHANGED', 'L2 изменил исходную цель')


def checked_schedule_result(result, source, *, operation, revalidate_block_configuration=False,
                            windows=(), derived=(), durations=None):
    """Не принимать чужой тип, недействующую проверку и изменение защищённых действий."""
    if not isinstance(result, ScheduleCandidate):
        raise PlannerError('SCHEDULER_RESULT_INVALID', 'L2 должен вернуть ScheduleCandidate')
    if result.scenario.scenario != source.scenario.scenario:
        raise PlannerError('SCHEDULER_RESULT_MISMATCH', 'Ответ относится к другой предметной задаче')
    if result.status == 'FEASIBLE':
        placed = {a.goal_id for a in result.actions}
        if (result.violations or result.checked_hash != schedule_hash(result)
                or len({a.name for a in result.actions}) != len(result.actions)
                or any(not g.optional and g.name not in placed for g in result.goals.get_items())):
            raise PlannerError('SCHEDULER_RESULT_INVALID', 'Допустимый ответ должен иметь действующую проверку')
    elif result.checked_hash is not None:
        raise PlannerError('SCHEDULER_RESULT_INVALID', 'Неподтверждённый ответ не должен иметь checked_hash')
    if operation == 'check':
        before, after = source, result
        if revalidate_block_configuration:
            before, after = source.clone(), result.clone()
            for plan in (before, after):
                for placement in plan.blocks:
                    placement.configuration_revalidation = {}
        if schedule_hash(after) != schedule_hash(before):
            raise PlannerError('SCHEDULER_CHECK_CHANGED', 'Проверка не должна перестраивать расписание')
    from planner.domain.mission.program_origin import record_program_result
    record_program_result(source, result)
    if operation != 'check':
        _check_input(source, result, windows, derived, durations or {})
    return result
