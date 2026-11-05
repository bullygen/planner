"""Spacecraft: перенос согласованного КРСДБ-сеанса в годовую программу.

Команды и исходный L4 контекст остаются версией проверенного svlbi расписания.
Миссионный L3 должен заново проверить общий prefix с ресурсами КА. Импорт
не выдаёт прежний короткий rollout за проверку состояния аппарата в миссии.
Антенная сеть и самостоятельный Single Dish не зависят от этого модуля.
"""

from copy import deepcopy
import math

from astropy.time import TimeDelta

from mission_planner.domain import BlockContract, ExperimentIntent, Goals, PlanNode, ScheduleCandidate, TimeWindow
from mission_planner.domain.hierarchy import configuration_hash, node_hash, template_actions_at_placement
from mission_planner.domain.plans import insert_block, require_checked
from mission_planner.domain.routines import routine_definitions_for, validate_routine_bindings
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.time import utc_time
from mission_planner.scenarios.spacecraft.spacecraft import validate_mission_events
from mission_planner.storage.local_project_store import digest


def _supported_epoch_offset(mission, source):
    """Запретить импорт через leap second до поддержки SI-шкалы SOAP adapter.

Astropy вычитает UTC эпохи в равномерной шкале TAI. Текущие SOAP payload и
output adapters используют datetime/timedelta, где leap second отсутствует.
Проверяется разность эпох и оба горизонта; допуск 2 microseconds учитывает
только округление datetime. Он не разрешает округлять реальную дату команды.
См. https://docs.astropy.org/en/stable/api/astropy.time.Time.html#astropy.time.Time.to_datetime
"""
    mission_epoch, source_epoch = utc_time(mission.epoch_utc), utc_time(source.epoch_utc)
    offset = float((source_epoch - mission_epoch).to_value('sec'))
    intervals = [(mission_epoch, source_epoch, offset)]
    for epoch, scenario in ((mission_epoch, mission), (source_epoch, source)):
        intervals.append((epoch, epoch + TimeDelta(scenario.horizon_s, format='sec'), scenario.horizon_s))
    try:
        compatible = all(abs((right.to_datetime() - left.to_datetime()).total_seconds() - duration) <= 2e-6
                         for left, right, duration in intervals)
    except ValueError:
        compatible = False  # Сама граница интервала находится внутри leap second.
    if not compatible:
        raise PlannerError('FIXED_SESSION_TIME_SCALE_UNSUPPORTED',
                           'SOAP adapter пока не поддерживает импорт миссии или сеанса через leap second')
    return offset


def import_fixed_session(mission, source, *, session_id, name, engines=None, routines=None):
    """Добавить frozen placement и его цели в ExperimentIntent общей программы.

Источник — проверенный ScheduleCandidate svlbi. Абсолютная дата определяется
его UTC эпохой и временами действий, без произвольного сдвига к началу окна.
Внешнее окно уже должно находиться в config.fixed_svlbi_sessions. Доступная
Single Dish наука назначается в остальные окна последующим L1 allocation.
"""
    if (not isinstance(mission, ExperimentIntent) or mission.scenario.scenario != 'spacecraft'
            or not isinstance(source, ScheduleCandidate) or source.scenario.scenario != 'svlbi'):
        raise PlannerError('FIXED_SESSION_INPUT_INVALID', 'Нужны spacecraft ExperimentIntent и проверенное svlbi расписание')
    if mission.initial_schedule is not None:
        raise PlannerError('MISSION_INPUT_INVALID', 'Импорт выполняется в программу до назначения начального расписания')
    require_checked(source)
    if source.diagnostics.get('check_level') != 'dynamics' or not source.actions:
        raise PlannerError('FIXED_SESSION_UNCHECKED', 'Сеанс требует непустого динамически проверенного плана')
    if not mission.scenario.sandbox and source.scenario.sandbox:
        raise PlannerError('FIXED_SESSION_SANDBOX', 'Учебный сеанс нельзя переносить в production программу')
    validate_mission_events(mission.scenario.config, horizon_s=mission.scenario.horizon_s)
    sessions = [s for s in mission.scenario.config.get('fixed_svlbi_sessions', []) if s.get('session_id') == session_id]
    if not isinstance(session_id, str) or not session_id or len(sessions) != 1:
        raise PlannerError('FIXED_SESSION_UNKNOWN', 'Нужно единственное согласованное окно с этим session_id')
    window = sessions[0]
    if any(p.node.provenance.get('fixed_session_id') == session_id for p in mission.blocks):
        raise PlannerError('FIXED_SESSION_DUPLICATE', 'Этот внешний сеанс уже материализован')
    if any(p.name == session_id for p in mission.blocks):
        raise PlannerError('BLOCK_DUPLICATE', 'ID размещения уже занят')
    offset = _supported_epoch_offset(mission.scenario, source.scenario)
    quantum = mission.scenario.time_quantum_s
    # Только численная нормализация уже совпадающего отсчёта; произвольный
    # перенос/округление реального времени команды не допускается.
    if not math.isfinite(offset) or abs(offset / quantum - round(offset / quantum)) > 1e-8:
        raise PlannerError('FIXED_SESSION_GRID', 'Разность эпох не лежит на миссионной временной сетке')
    offset = round(offset / quantum) * quantum
    for action in source.actions:
        begin, end = offset + action.start_s, offset + action.get_end_s()
        if not (0 <= window['start_s'] <= begin < end <= window['end_s'] <= mission.scenario.horizon_s):
            raise PlannerError('FIXED_SESSION_WINDOW', 'Все команды должны лежать в согласованном окне миссии', action=action.name)
        if any(abs(t / quantum - round(t / quantum)) > 1e-8 for t in (begin, action.duration_s)):
            raise PlannerError('FIXED_SESSION_GRID', 'Команды сеанса не совпадают с сеткой миссии', action=action.name)
    result = mission.clone()
    result.name = name
    catalogue = {s['source_id']: s for s in result.scenario.config.get('sources', [])}
    from mission_planner.scenarios.svlbi_calibration import resolved_sources
    for target in resolved_sources(source.scenario).values():
        old = catalogue.get(target['source_id'])
        if old is not None and any(old.get(k) != target.get(k) for k in ('frame', 'ra_rad', 'dec_rad')):
            raise PlannerError('FIXED_SESSION_SOURCE_CONFLICT', 'ID источника имеет другие координаты', source_id=target['source_id'])
        if old is None:
            catalogue[target['source_id']] = deepcopy(target)
    result.scenario.config['sources'] = list(catalogue.values())
    if (mission.scenario.profile.observation, mission.scenario.profile.science) != ('mission_observation', 'mission_science'):
        result.scenario.profile.config['single_dish_profile'] = mission.scenario.profile.to_dict()
    result.scenario.profile.observation = 'mission_observation'
    result.scenario.profile.science = 'mission_science'
    from mission_planner.scenarios.spacecraft.spacecraft_session_routines import transfer_routines
    transfer = transfer_routines(mission, result, source, engines=engines, routines=routines)
    origin = min(a.start_s for a in source.actions)
    span = max(a.get_end_s() for a in source.actions) - origin
    start = offset + origin
    goals, actions = Goals(name=session_id + '-goals'), []
    for original in source.actions:
        action = original.clone()
        action.start_s -= origin
        action.parameters['fixed_session_id'] = session_id
        goal = transfer(source.goals.get(original.goal_id).clone(), offset)
        if 'routine_clock_origin_s' in goal.parameters:
            action.parameters['routine_clock_origin_s'] = goal.parameters['routine_clock_origin_s']
        goal.parameters['fixed_session_id'] = session_id
        goals.add(goal)
        actions.append(action)
    node = PlanNode(name=session_id + '-template', level='session', actions=actions, goals=goals,
        routine_definitions=routine_definitions_for(goals.get_items(), source.scenario.config.get('routine_definitions', {})),
        bounds=[TimeWindow(name='fixed-date', start_s=start, end_s=start + span)])
    # insert_block назначает IDs и переносит ссылки. На этой стадии контракт
    # ещё не переносится: прежняя проверка source не относится к миссионному L3.
    existing = [a for p in result.blocks for a in template_actions_at_placement(p, scenario=result.scenario)]
    temporary = ScheduleCandidate(name='session-import', scenario=result.scenario.clone(), goals=result.goals.clone(),
                                  actions=existing, blocks=[p.clone() for p in result.blocks])
    placed = insert_block(temporary, node, start, {}, name='materialized-session', placement_id=session_id, recheck=True)
    placement = placed.blocks[-1]
    context = {'scenario': source.scenario.to_dict(), 'source_schedule_hash': source.checked_hash,
               'source_configuration_hash': configuration_hash(source.scenario), 'epoch_offset_s': offset,
               'external_window': deepcopy(window), 'source_action_ids': [a.name for a in source.actions]}
    placement.node.contract = BlockContract(name='session-contract', validated_config_hashes=[],
        duration={'nominal': span}, science_contract={'scenario': 'svlbi', 'session_id': session_id,
            'source_context': context, 'source_context_hash': digest(context)})
    placement.node.mode = 'FROZEN'
    placement.node.provenance = {'fixed_session_id': session_id, 'source_schedule': source.name,
                                'source_schedule_hash': source.checked_hash, 'mission_dynamics_pending': True}
    placement.node.provenance['content_hash'] = node_hash(placement.node)
    # Не переносим временные locked_actions из вспомогательного ScheduleCandidate:
    # их полный набор формирует causal prefix конкретного окна кампании.
    result.goals, result.blocks = placed.goals, placed.blocks
    if 'routine_definitions' in placed.scenario.config:
        result.scenario.config['routine_definitions'] = deepcopy(placed.scenario.config['routine_definitions'])
    validate_routine_bindings(result)
    result.provenance = {'parent_program': mission.name, 'imported_fixed_session': session_id,
                         'mission_dynamics_pending': True}
    return result
