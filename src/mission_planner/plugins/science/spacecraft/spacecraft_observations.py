"""Spacecraft §§4–5: представление общей ObservationGoal и вычисленные статусы.

Проекция читает сохранённые доказательства L2/L3/L4. Она не запускает модели,
не меняет исходную цель и не вводит специальную сущность MSB.
"""

from copy import deepcopy

from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.plugins.scheduler.spacecraft.spacecraft_predicates import GROUPS, predicate_groups, validate_predicate_bindings

OBSERVATION_KINDS = {'point', 'scan_bkna', 'scan_spacecraft', 'spectral_survey',
                     'calibration', 'science_scan', 'calibration_scan'}


def observation_context(entity):
    """Сопоставить сертификаты с текущим планом; неполный L3 не стирает исполненную часть."""
    kind = type(entity).__name__
    schedule = entity if kind == 'ScheduleCandidate' else getattr(entity, 'schedule', None)
    intent = entity if kind == 'ExperimentIntent' else None
    if schedule is None and intent is None:
        raise PlannerError('OBSERVATION_CONTEXT_INVALID', 'Нужны задача, расписание или результат исполнения')
    scene = (schedule or intent).scenario
    if scene.scenario != 'spacecraft':
        raise PlannerError('SCENARIO_UNSUPPORTED', 'Представление относится к программе spacecraft')
    goals = (schedule or intent).goals.get_items()
    sources = {source['source_id']: source for source in scene.config.get('sources', [])}
    if any(goal.kind == 'calibration' for goal in goals):
        from mission_planner.plugins.scheduler.spacecraft.spacecraft_calibration import calibration_sources
        for source in calibration_sources(scene):
            previous = sources.get(source['source_id'])
            if previous is not None and any(previous.get(field) != source.get(field) for field in ('frame', 'ra_rad', 'dec_rad')):
                raise PlannerError('OBSERVATION_CONTEXT_MISMATCH', 'Координаты источника расходятся между каталогами', source_id=source['source_id'])
            sources[source['source_id']] = source
    checked, check_error = False, None
    fingerprint = schedule_hash(schedule) if schedule is not None else None
    if schedule is not None:
        try:
            require_checked(schedule)
            validate_predicate_bindings(scene, schedule.goals.get_items(), schedule.blocks)
            checked = True
        except PlannerError as error:
            check_error = error.code
    twin = entity if kind == 'TwinRunResult' else getattr(entity, 'twin', None)
    if twin is not None and schedule_hash(twin.schedule) != fingerprint:
        raise PlannerError('OBSERVATION_CONTEXT_MISMATCH', 'Маска исполнения относится к другой версии расписания')
    executed = {action.goal_id: action for action in twin.executed_actions} if twin is not None else {}
    if twin is not None:
        planned = {action.goal_id: action for action in schedule.actions}
        if len(executed) != len(twin.executed_actions):
            raise PlannerError('OBSERVATION_CONTEXT_MISMATCH', 'Повторная цель в маске исполнения')
        for key, actual in executed.items():
            original = planned.get(key)
            if (original is None or actual.target_id != original.target_id or actual.kind != original.kind
                    or actual.start_s != original.start_s or actual.get_end_s() > original.get_end_s()):
                raise PlannerError('OBSERVATION_CONTEXT_MISMATCH', 'Маска исполнения не соответствует расписанию', goal=key)
    repair = schedule.diagnostics.get('repair_receipt', {}) if schedule is not None else {}
    repaired = checked and repair.get('result_schedule_hash') == fingerprint and repair.get('operation') == 'repair'
    science = getattr(entity, 'science', None)
    science_status = (science.metrics.get('observation_status', {}) if science is not None
                      and science.provenance.get('schedule_hash') == fingerprint else {})
    return {'schedule': schedule, 'scene': scene, 'goals': goals,
        'checked': checked, 'check_error': check_error, 'repaired': repaired, 'twin': twin,
        'executed': executed, 'science_status': science_status,
        'science_completion': science.metrics.get('observation_completion', {}) if science is not None
            and science.provenance.get('schedule_hash') == fingerprint else {},
        'actions': {action.goal_id: action for action in schedule.actions} if schedule is not None else {},
        'sources': sources}


def observation_status(goal, context):
    """Status не служит сертификатом сам по себе: отдельно показаны проверки и стадия."""
    schedule, twin = context['schedule'], context['twin']
    action = context['actions'].get(goal.name)
    locked = action is not None and (action.locked or action.start_s < context['scene'].config.get('past_until_s', 0))
    evidence = {'l2_checked': context['checked'],
        'l3_validated': bool(twin.success) if twin is not None else bool(context['checked'] and schedule.diagnostics.get('check_level') == 'dynamics'),
        'locked': bool(locked), 'repair_applied': bool(context['repaired']),
        'stage': 'execution' if twin is not None else 'schedule' if schedule is not None else 'intent'}
    if goal.name in context['science_status']:
        value = context['science_status'][goal.name]
        if value in {'COMPLETED', 'FAILED', 'SKIPPED', 'BLOCKED'}:
            evidence['stage'] = 'science'
            return value, evidence
    if twin is not None:
        executed = context['executed'].get(goal.name)
        if executed is not None:
            if executed.target_id != goal.target_id or executed.kind != goal.kind:
                raise PlannerError('OBSERVATION_CONTEXT_MISMATCH', 'Исполненное действие не соответствует цели', goal=goal.name)
            return ('COMPLETED' if executed.duration_s >= goal.duration_s else 'FAILED'), evidence
        return ('FAILED' if action is not None else 'SKIPPED' if goal.optional else 'BLOCKED'), evidence
    # Lock — запрет редактирования; он не подтверждает геометрию или динамику.
    if locked:
        return 'LOCKED', evidence
    if schedule is None or schedule.status == 'DRAFT' or schedule.status == 'FEASIBLE' and not context['checked']:
        return 'PENDING', evidence
    if not context['checked']:
        return 'BLOCKED', evidence
    if action is None:
        return ('SKIPPED' if goal.optional else 'BLOCKED'), evidence
    return ('FEASIBLE_WITH_REPAIR' if context['repaired'] else 'FEASIBLE'), evidence


def observation_record(goal, context):
    """Собрать поля §4 из общей цели и входов модели, без выдуманных неизвестных величин."""
    source = context['sources'].get(goal.target_id, {})
    parameters = goal.parameters
    action = context['actions'].get(goal.name)
    status, evidence = observation_status(goal, context)
    instrument = deepcopy(parameters.get('instrument', {}))
    for field in ('name', 'frequency', 'bandwidth', 'filter', 'receiver_groups'):
        instrument.setdefault(field, None)
    scan = parameters.get('instrument_contract', {}).get('scan', {})
    # Полная trajectory остаётся в JSON выбранной цели; список не копирует большой массив.
    trajectory = parameters.get('attitude_trajectory')
    kwargs = {'pos_angle': scan.get('position_angle_rad'), 'height': scan.get('height_rad'),
              'width': scan.get('width_rad'), 'trajectory': deepcopy(scan.get('trajectory')), 'method': scan.get('method')}
    if goal.kind == 'scan_bkna':
        kwargs.update(position_angle_frame=scan.get('position_angle_frame'),
                      center_icrf_rad=deepcopy(scan.get('center_icrf_rad')),
                      field_axis_body=deepcopy(scan.get('field_axis_body')))
    if trajectory is not None:
        kwargs['trajectory'] = {'parameter': 'attitude_trajectory', 'samples': len(trajectory.get('offset_s', []))}
    memory = deepcopy(parameters.get('memory', {}))
    memory.setdefault('storage_policy', None)
    memory.setdefault('estimated_bytes', None)
    predicates = predicate_groups(parameters.get('predicates', {}))
    predicate_context = context['scene'].config.get('observation_predicate_context', {})
    deferred = {rule['name'] for rule in predicate_context.get('constraints', [])} - {
        rule.get('name') for rule in context['scene'].config.get('constraints', [])}
    return {'id': goal.name, 'target_id': goal.target_id, 'obs_type': {'name': goal.kind, 'status': status},
        'checks': evidence, 'coords': {'ra': source.get('ra_rad'), 'dec': source.get('dec_rad'), 'frame': source.get('frame'),
            'scan': {'flag': goal.kind in {'scan_bkna', 'scan_spacecraft'}, 'kwargs': kwargs}},
        'instrument': instrument, 'object': {'name': goal.target_id, 'history_ref': parameters.get('object_history_ref', source.get('history_ref'))},
        'resources': list(goal.resources),
        'interval': {'duration': goal.duration_s, 'moment_start': action.start_s if action else None,
            'moment_end': action.get_end_s() if action else None,
            'windows': [{'start_s': w.start_s, 'end_s': w.end_s} for w in goal.windows],
            'kwargs': {'flag_is_calibration_needed': parameters.get('flag_is_calibration_needed', False),
                       'flag_is_slew_needed': parameters.get('flag_is_slew_needed')}},
        'memory': memory, 'value': {'scientific': parameters.get('scientific_value'), 'urgency': parameters.get('urgency'), 'priority': goal.priority,
                                 'completion_fraction': context['science_completion'].get(goal.name)},
        'predicates': {group: list(predicates.get(group, [])) for group in GROUPS},
        'predicate_scope': {group: {'active': [name for name in predicates.get(group, []) if name not in deferred],
                                   'deferred': [name for name in predicates.get(group, []) if name in deferred]} for group in GROUPS},
        'units': {'coords.ra': 'rad', 'coords.dec': 'rad', 'interval.duration': 's', 'interval.moment_start': 's',
                  'coords.scan.kwargs.pos_angle': 'rad', 'coords.scan.kwargs.height': 'rad',
                  'coords.scan.kwargs.width': 'rad', 'coords.scan.kwargs.center_icrf_rad': 'rad',
                  'coords.scan.kwargs.field_axis_body': '1',
                  'interval.moment_end': 's', 'memory.estimated_bytes': 'byte'}}


def observations_report(entity, *, offset=0, limit=100):
    """Постраничная проекция не загружает telemetry, ковариации или массивы изображений."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise PlannerError('OBSERVATION_PAGE_INVALID', 'Нужны offset ≥ 0 и limit от 1 до 100')
    context = observation_context(entity)
    goals = [goal for goal in context['goals'] if goal.kind in OBSERVATION_KINDS]
    return {'schema_version': 'spacecraft-observations-1.0', 'total': len(goals), 'offset': offset, 'limit': limit,
            'epoch_utc': context['scene'].epoch_utc, 'check_error': context['check_error'],
            'observations': [observation_record(goal, context) for goal in goals[offset:offset+limit]]}


class SpacecraftObservations(ScenarioTask):
    """Показать статусы и контракты наблюдений КА по сохранённым результатам."""

    TASK = 'spacecraft_observations'
    PARAMETERS_SCHEMA = object_schema({key: {'anyOf': [{'type': 'integer'}, {'type': 'string', 'pattern': '^[+-]?[0-9]+$'}]}
                                 for key in ('offset', 'limit')}, error_code='OBSERVATION_PAGE_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True

    def _report(self, obj, attributes):
        """Параметры HTTP query приводятся явно; чужие параметры не игнорируются."""
        if set(attributes) - {'offset', 'limit'}:
            raise PlannerError('OBSERVATION_PAGE_INVALID', 'Поддержаны offset и limit')
        try:
            values = {key: int(value) if isinstance(value, str) else value for key,value in attributes.items()}
        except ValueError as error:
            raise PlannerError('OBSERVATION_PAGE_INVALID', 'Параметры страницы должны быть целыми') from error
        return observations_report(obj, **values)

    run_experimentintent = _report
    run_schedulecandidate = _report
    run_twinrunresult = _report
    run_planevaluation = _report
