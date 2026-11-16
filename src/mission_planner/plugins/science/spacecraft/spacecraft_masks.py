"""L4 spacecraft/svlbi: потеря данных без отката физического исполнения.

Отказ самого скана и временная недоступность источника не отключают прибор.
Криохолодильник, приёмники и SSD требуют отдельного L3 ресурсного воздействия.
Интервалы полуоткрытые; частичные данные не заменяются долей числа полос.
"""

import math

from mission_planner.errors import PlannerError

KINDS = ('scan_failed', 'calibrator_unavailable', 'target_unavailable')
CALIBRATIONS = ('calibration', 'calibration_scan')


def union(intervals):
    """Объединить пересечения и смежные интервалы без временной растровой сетки."""
    result = []
    for begin, end in sorted(intervals):
        if end <= begin:
            continue
        if result and begin <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([begin, end])
    return result


def duration(intervals):
    """Физические секунды объединения; одна экспозиция не считается по baseline."""
    return math.fsum(b-a for a, b in union(intervals))


def _ids(value):
    """Непустая ссылка на явно выбранные цели, действия или источники."""
    if (not isinstance(value, list) or not value or any(not isinstance(key, str) or not key for key in value)
            or len(set(value)) != len(value)):
        raise PlannerError('OBSERVATION_FAULT_INVALID', 'Нужен непустой список уникальных ID')
    return value


def validate_event(event):
    """Формат и конечные границы, в том числе после переноса оси fixed session."""
    if not isinstance(event, dict) or event.get('type') not in KINDS:
        raise PlannerError('OBSERVATION_FAULT_INVALID', 'Неизвестная маска данных КА')
    if event['type'] == 'scan_failed':
        keys = set(event) - {'type'}
        if keys not in ({'scan_ids'}, {'goal_ids'}):
            raise PlannerError('OBSERVATION_FAULT_INVALID', 'scan_failed требует ровно scan_ids либо goal_ids')
        _ids(event[next(iter(keys))])
    else:
        if set(event) != {'type', 'source_ids', 'start_s', 'end_s'}:
            raise PlannerError('OBSERVATION_FAULT_INVALID', 'Недоступность источника требует source_ids, start_s, end_s')
        _ids(event['source_ids'])
        if (any(type(event[k]) not in (int, float) or not math.isfinite(event[k]) for k in ('start_s', 'end_s'))
                or event['end_s'] <= event['start_s']):
            raise PlannerError('OBSERVATION_FAULT_INVALID', 'Нужен конечный полуоткрытый интервал положительной длины')


def usable_intervals(schedule, action, band=None, *, losses=()):
    """Оставить точные интервалы пригодных данных; состояние/команды не менять."""
    removed = []
    for event in schedule.scenario.config.get('observation_failures', []):
        validate_event(event)
        if event['type'] == 'scan_failed':
            matched = action.name in event.get('scan_ids', []) or action.goal_id in event.get('goal_ids', [])
        else:
            matched = action.target_id in event['source_ids'] and (
                event['type'] != 'calibrator_unavailable' or action.kind in CALIBRATIONS)
        if matched:
            removed.append([max(action.start_s, event.get('start_s', action.start_s)),
                            min(action.get_end_s(), event.get('end_s', action.get_end_s()))])
    for loss in losses:
        if loss['action_id'] == action.name and (band is None or loss['band'] == band):
            removed.append([max(action.start_s, loss['start_s']), min(action.get_end_s(), loss['end_s'])])
    result, current = [], action.start_s
    for begin, end in union(removed):
        if begin > current:
            result.append([current, begin])
        current = max(current, end)
    if current < action.get_end_s():
        result.append([current, action.get_end_s()])
    return result


def complete(schedule, action, band=None, *, losses=()):
    """Калибровка должна сохранить весь запрошенный интервал своей полосы."""
    return usable_intervals(schedule, action, band, losses=losses) == [[action.start_s, action.get_end_s()]]


def intersect(groups):
    """Экспозиция полного набора полос; сохраняется каждая полоса отдельно."""
    result = None
    for intervals in groups:
        result = union(intervals) if result is None else union(
            (max(a, c), min(b, d)) for a, b in result for c, d in intervals)
    return result or []


def assessment(schedule, selected_ids, intervals_by_action):
    """Секунды объединения по действию; baseline и полосы не множат время."""
    selected = set(selected_ids)
    actions = [a for a in schedule.actions if a.name in selected]
    seconds = math.fsum(duration(intervals_by_action.get(a.name, [])) for a in actions)
    return {'success': all(complete_intervals(a, intervals_by_action.get(a.name, [])) for a in actions) if actions else None,
            'usable_exposure_s': seconds, 'exposure_definition': 'all_requested_bands_simultaneously'}


def complete_intervals(action, intervals):
    """Полное покрытие планового действия без допуска, скрывающего потерю."""
    return union(intervals) == [[action.start_s, action.get_end_s()]]


def execution_losses(execution):
    """Маски L3 хранятся один раз в конечном ресурсном состоянии, а не в каждом отсчёте."""
    return execution.final_state.get('resources', {}).get('data_loss_intervals', [])


def data_assessment(execution, dataset):
    """Общий выход observer → ансамбль, без научного усреднения разных полос."""
    value = dataset.provenance['observation_assessment']
    return dict(value) if value is not None else None


def compile_events(scenario, failures, *, schedule=None):
    """Разрешить ID до запуска twin, сохранив общий MSB тип Action/Goal."""
    for event in failures:
        validate_event(event)
        if event['type'] == 'scan_failed':
            if schedule is None:
                continue
            selector = 'scan_ids' if 'scan_ids' in event else 'goal_ids'
            actions = [a for a in schedule.actions if a.parameters.get('produces_observations') or a.kind in CALIBRATIONS]
            known = {a.name for a in actions} if selector == 'scan_ids' else {
                g.name for g in schedule.goals.get_items() if g.parameters.get('produces_observations') or g.kind in CALIBRATIONS}
            if set(event[selector]) - known:
                raise PlannerError('OBSERVATION_FAULT_INVALID', 'Маска ссылается на неизвестное наблюдение')
            if any(a.start_s < scenario.config.get('past_until_s', 0.) for a in actions
                   if (a.name if selector == 'scan_ids' else a.goal_id) in event[selector]):
                raise PlannerError('OBSERVATION_FAULT_INVALID', 'Маска не изменяет зафиксированное прошлое')
        else:
            if not scenario.config.get('past_until_s', 0.) <= event['start_s'] < event['end_s'] <= scenario.horizon_s:
                raise PlannerError('OBSERVATION_FAULT_INVALID', 'Интервал недоступности должен лежать в будущем горизонте')
            calibrator_only = event['type'] == 'calibrator_unavailable'
            known = set() if calibrator_only else {s['source_id'] for s in scenario.config.get('sources', [])}
            from mission_planner.plugins.scheduler.spacecraft.spacecraft_calibration import calibration_sources
            known.update(s['source_id'] for s in calibration_sources(scenario))
            if scenario.config.get('svlbi_calibration'):
                from mission_planner.plugins.scheduler.spacecraft.interferometry_calibration import catalogue
                known.update(s['source_id'] for s in catalogue(scenario).data['sources'])
            if schedule is not None:
                known.update(a.target_id for a in schedule.actions if not calibrator_only or a.kind in CALIBRATIONS)
            if set(event['source_ids']) - known:
                raise PlannerError('OBSERVATION_FAULT_INVALID', 'Неизвестный источник в маске данных')
    return failures
