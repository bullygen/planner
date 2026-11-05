"""Spacecraft/SVLBI: отказ → неизменяемое прошлое → локальный L2 → replay.

SOAP не предоставляет полного checkpoint контроллера: пересчитываются исходная
эпоха, команды и FIFO. Состояние в receipt является свидетельством, не стартом
новой придуманной динамики. Полосы, мощности, маршруты записи не подменяются.
"""

import math
from copy import deepcopy

from mission_planner.domain import Violation
from mission_planner.domain.plans import advance_horizon, require_checked, schedule_approximation, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.spacecraft.spacecraft_masks import CALIBRATIONS
from mission_planner.plugins.science.spacecraft.spacecraft_masks import duration
from mission_planner.plugins.science.spacecraft.spacecraft_masks import intersect
from mission_planner.plugins.science.spacecraft.spacecraft_masks import union
from mission_planner.plugins.science.spacecraft.spacecraft_masks import usable_intervals
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import compile_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_hardware import disabled_bands
from mission_planner.storage.local_project_store import digest


def repair_feedback(schedule):
    """Известные проектные сроки; физически измеряемые сроки остаются за L3."""
    from mission_planner.plugins.twin.spacecraft.spacecraft_dump_failures import repair_feedback as dump_requirements
    return dump_requirements(schedule)


def validate_event(scenario, registry, event, *, window_s, schedule=None):
    """Точное время обнаружения; все новые воздействия начинаются не раньше него."""
    if (scenario.scenario not in ('spacecraft', 'svlbi') or not isinstance(event, dict)
            or set(event) != {'at_s', 'failures'} or not isinstance(event['failures'], list) or not event['failures']
            or type(event['at_s']) not in (int, float) or not math.isfinite(event['at_s'])
            or not scenario.config.get('past_until_s', 0.) <= event['at_s'] <= window_s[0]):
        raise PlannerError('RECOVERY_EVENT_INVALID', 'Нужны at_s и непустой failures; событие предшествует будущему окну')
    at = event['at_s']
    compile_failures(scenario, event['failures'], schedule=schedule, registry=registry)
    for fault in event['failures']:
        if not isinstance(fault, dict):
            raise PlannerError('RECOVERY_EVENT_INVALID', 'Каждый отказ должен быть объектом')
        if fault.get('type') == 'SOAP_model_parameter_perturbation':
            raise PlannerError('RECOVERY_EVENT_INVALID', 'Covariance задаёт MC ансамбль, а recovery требует конкретного события')
        if fault.get('type') in ('solar_generation_low', 'battery_capacity_degraded') and at != 0:
            raise PlannerError('RECOVERY_EVENT_INVALID', 'Эта энергетическая модель меняет только исходное состояние при at_s=0')
        if fault.get('at_s', fault.get('start_s', at)) < at:
            raise PlannerError('RECOVERY_EVENT_INVALID', 'Новый отказ не переписывает прошлое до at_s')
        if schedule is not None and fault.get('type') == 'scan_failed':
            selected = [a for a in schedule.actions if a.name in fault.get('scan_ids', []) or a.goal_id in fault.get('goal_ids', [])]
            if any(a.start_s < at for a in selected):
                raise PlannerError('RECOVERY_EVENT_INVALID', 'scan_failed не меняет начатое наблюдение; повтор требует отдельной цели')
        if schedule is not None and fault.get('type') == 'dump_long_stabilization' and any(
                a.goal_id in fault['dump_goal_ids'] and a.start_s < at for a in schedule.actions):
            raise PlannerError('RECOVERY_EVENT_INVALID', 'Новый отказ стабилизации применяется к ещё не начатым разгрузкам')
    if schedule is not None:
        require_checked(schedule)
        if schedule.diagnostics.get('check_level') != 'dynamics' or not any(
                math.isclose(row.get('time_s', -math.inf), at, rel_tol=0, abs_tol=1e-7) for row in schedule.state_trace):
            raise PlannerError('EVENT_STATE_UNAVAILABLE', 'Нужен фактический отсчёт L3 точно в at_s; интерполяция checkpoint не выполняется')


def _rules(candidate, selected):
    """Точные необходимые условия доступности; общего science score здесь нет."""
    config = candidate.scenario.config
    from mission_planner.physics.instrumentation.instrument_bands import cryogenic_groups
    cold = cryogenic_groups(config['resources']) if any(fault['type'] == 'cryocooler_failure' for fault in config.get('hardware_failures', [])) else ()
    for goal in candidate.goals.get_items():
        if goal.name not in selected or not (goal.parameters.get('produces_observations') or goal.kind in CALIBRATIONS):
            continue
        bad = []
        for fault in config.get('observation_failures', []):
            if fault['type'] == 'scan_failed':
                if goal.name in fault.get('goal_ids', []):
                    bad.append([0., candidate.scenario.horizon_s])
            elif goal.target_id in fault['source_ids'] and (fault['type'] != 'calibrator_unavailable' or goal.kind in CALIBRATIONS):
                bad.append([fault['start_s'], fault['end_s']])
        for fault in config.get('hardware_failures', []):
            lost_band = set(goal.parameters.get('bands', [])) & disabled_bands([fault], fault['at_s'], cryogenic=cold)
            lost_write = fault['type'] == 'formatter_storage_group_failure' and any(
                any(stream['group_fractions'][i] > 0 for i in fault['group_indices'])
                for stream in goal.parameters.get('recording_streams', []))
            if lost_band or lost_write:
                bad.append([fault['at_s'], candidate.scenario.horizon_s])
        partial = goal.kind not in CALIBRATIONS and goal.parameters.get('partial_science_allowed', False)
        for i, (a, b) in enumerate(union(bad)):
            # Полное наблюдение не пересекает отказ; частичное имеет ненулевой
            # пригодный интервал. Окончательная проверка включает потерю FIFO.
            source = f'start < {a!r} or start + duration > {b!r}' if partial else f'start >= {b!r} or start + duration <= {a!r}'
            yield {'name': f'recovery-availability:{goal.name}:{i}', 'kind': 'hard', 'approval_state': 'released',
                'expression': {'kind': 'formula', 'source': source, 'goal_ids': [goal.name]},
                'units': {'start': 's', 'duration': 's'}}


def prepare(schedule, event, *, window_s, goal_ids):
    """Копировать входы и малые сертификаты, не размножая телеметрию родителя."""
    require_checked(schedule)
    at = event['at_s']
    samples = [deepcopy(row) for row in schedule.state_trace if math.isclose(row.get('time_s', -math.inf), at, rel_tol=0, abs_tol=1e-7)]
    if not samples or schedule.diagnostics.get('check_level') != 'dynamics':
        raise PlannerError('EVENT_STATE_UNAVAILABLE', 'Нужен точный отсчёт физически проверенного плана')
    lean = schedule_approximation(schedule)
    lean.status, lean.checked_hash = schedule.status, schedule.checked_hash
    lean.diagnostics = {k: deepcopy(schedule.diagnostics[k]) for k in
        ('check_level', 'soft_constraints', 'formula_constraints', 'precedence_constraints') if k in schedule.diagnostics}
    lean.repaired_decisions = deepcopy(schedule.repaired_decisions)
    # Сначала проверить сертификат и защитить начавшиеся действия; отказы
    # меняют условия исполнения, но не записанную последовательность команд.
    candidate = advance_horizon(lean, at, name='recovery-draft')
    failures = deepcopy(event['failures'])
    for fault in failures:
        if fault['type'] == 'scan_failed' and 'scan_ids' in fault:
            ids = set(fault.pop('scan_ids'))
            fault['goal_ids'] = sorted({a.goal_id for a in candidate.actions if a.name in ids})
    apply_failures(candidate, failures)
    for fault in candidate.scenario.config.get('observation_failures', []):
        if fault['type'] == 'scan_failed' and 'scan_ids' in fault:
            ids = set(fault.pop('scan_ids'))
            fault['goal_ids'] = sorted({a.goal_id for a in candidate.actions if a.name in ids})
    from mission_planner.plugins.scheduler.window import PlanningWindow
    window = PlanningWindow.prepare(candidate, *window_s, goal_ids=goal_ids)
    candidate.scenario.config.setdefault('constraints', []).extend(_rules(candidate, set(goal_ids)))
    candidate.scenario.config['recovery_data_requirements'] = {'at_s': at, 'goal_ids': list(goal_ids)}
    receipt = {'event': deepcopy(event), 'event_hash': digest(event), 'at_s': at, 'window_s': list(window_s),
        'goal_ids': list(goal_ids), 'parent_schedule': schedule.name, 'parent_checked_hash': schedule.checked_hash,
        'state_samples': samples, 'state_samples_hash': digest(samples),
        'state_source': 'parent-L3-exact-samples; full-prefix-replay-required', 'history': 'full-prefix-replay',
        'preserved_actions_hash': digest([a.to_dict() for a in window.preserved]), 'draft_schedule_hash': schedule_hash(candidate)}
    return candidate, receipt


def data_violations(execution):
    """L2 проверяет будущее; потери прошлого остаются в L4 научной метрике.

Вызывается после L3 и при causal prefix. Не изменяет физический успех L3 или
его execution masks. Отсутствующие в текущем prefix цели ещё не проверяются.
"""
    schedule = execution.schedule
    policy = schedule.scenario.config.get('recovery_data_requirements')
    if policy is None:
        return []
    resources = execution.final_state.get('resources', {})
    if schedule.scenario.config.get('hardware_failures') and 'data_loss_intervals' not in resources:
        raise PlannerError('RECOVERY_STATE_UNAVAILABLE', 'L3 не вернул учёт данных аппаратного отказа')
    losses = resources.get('data_loss_intervals', [])
    errors = []
    for action in schedule.actions:
        if (action.goal_id not in policy['goal_ids'] or action.start_s < policy['at_s']
                or action.get_end_s() > schedule.scenario.horizon_s
                or not (action.parameters.get('produces_observations') or action.kind in CALIBRATIONS)):
            continue
        bands = action.parameters.get('bands') or [None]
        usable = intersect(usable_intervals(schedule, action, band, losses=losses) for band in bands)
        partial = action.kind not in CALIBRATIONS and action.parameters.get('partial_science_allowed', False)
        if not (duration(usable) > 0 if partial else usable == [[action.start_s, action.get_end_s()]]):
            errors.append(Violation(name=f'recovery-data:{action.name}', code='RECOVERY_DATA_UNAVAILABLE',
                message='Будущее наблюдение не сохраняет требуемые данные после отказа',
                activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))
    return errors
