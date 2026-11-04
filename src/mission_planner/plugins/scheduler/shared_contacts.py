"""Bounded first-fit coordination of explicitly selected, fixed-duration contacts.

This baseline chooses shared-resource windows, then the caller re-runs every
affected local scheduler and the joint checker. It is not an optimality or
mission infeasibility proof; it never widens the original goal windows.
"""

import math
from copy import deepcopy

from mission_planner.domain import TimeWindow
from mission_planner.domain.concurrent_resources import ConcurrentResources
from mission_planner.errors import PlannerError


def validate_planning(policy, assets, intents):
    if not isinstance(policy, dict) or policy.get('method') not in ('independent', 'shared_contact_greedy'):
        raise PlannerError('ASSET_PLANNING_INVALID', 'Нужен independent или shared_contact_greedy')
    if policy['method'] == 'independent':
        if set(policy) != {'method'}:
            raise PlannerError('ASSET_PLANNING_INVALID', 'Independent не принимает параметры поиска')
        return
    if (set(policy) != {'method', 'order', 'max_checks'} or type(policy['max_checks']) is not int or policy['max_checks'] < 1
            or not isinstance(policy['order'], list) or not policy['order']):
        raise PlannerError('ASSET_PLANNING_INVALID', 'Нужны непустой порядок контактов и положительный max_checks')
    definitions = {asset['asset_id']: (asset, {goal.name: goal for goal in intent.goals.get_items()})
                   for asset, intent in zip(assets, intents, strict=True)}
    seen = set()
    for item in policy['order']:
        if (not isinstance(item, dict) or set(item) != {'asset_id', 'goal_id'}
                or any(not isinstance(item[key], str) or not item[key] for key in item)):
            raise PlannerError('ASSET_PLANNING_INVALID', 'Контакт задаётся asset_id и goal_id')
        key = (item['asset_id'], item['goal_id'])
        if key in seen or key[0] not in definitions or key[1] not in definitions[key[0]][1]:
            raise PlannerError('ASSET_PLANNING_INVALID', 'Повтор контакта или неизвестный объект/цель')
        seen.add(key)
        asset, goals = definitions[key[0]]
        if not set(goals[key[1]].resources).intersection(asset['shared_bindings']):
            raise PlannerError('ASSET_PLANNING_INVALID', 'Выбранная цель не использует общий ресурс')


def coordinate_contacts(study, intents, schedules, bookings, booking_sources, *, control_check=None):
    """Return new intents with exact chosen contact windows and explicit search evidence."""
    policy = study['planning']
    validate_planning(policy, study['assets'], intents)
    if policy['method'] != 'shared_contact_greedy':
        raise PlannerError('ASSET_PLANNING_INVALID', 'Этот координатор исполняет только shared_contact_greedy')
    indices = {asset['asset_id']: index for index, asset in enumerate(study['assets'])}
    selected = {(row['asset_id'], row['goal_id']) for row in policy['order']}
    mapped, reserved = {}, []
    for booking in bookings:
        source = booking_sources[booking.name]
        key = (source['asset_id'], source['goal_id'])
        if key in selected:
            if key in mapped:
                raise PlannerError('SHARED_CONTACT_UNSUPPORTED', 'Координатор требует одно действие на выбранную цель')
            mapped[key] = booking
        else:
            reserved.append(booking)
    report = {'method': policy['method'], 'status': 'UNKNOWN', 'order': deepcopy(policy['order']),
        'max_checks': policy['max_checks'], 'candidate_checks': 0, 'placements': [], 'failure_reason': None,
        'scope': 'first fit in the declared order; shared capacity/windows only; local replanning and joint recheck required',
        'optimality_proven': False, 'infeasibility_proven': False}
    capacity = ConcurrentResources({'concurrent_actions': {'resource_limits': study['shared_resources'],
                                                          'compatible_pairs': [['shared_booking', 'shared_booking']]}})
    if capacity.violations(reserved):
        report['failure_reason'] = 'unselected_bookings_conflict'
        return None, report
    replacements = [intent.clone() for intent in intents]
    for item in policy['order']:
        if control_check is not None:
            control_check()
        key = (item['asset_id'], item['goal_id'])
        if key not in mapped:
            report['failure_reason'] = 'selected_contact_not_in_initial_plan'
            return None, report
        index = indices[key[0]]
        intent, plan, booking = replacements[index], schedules[index], mapped[key]
        goal = intent.goals.get(key[1])
        actual = next(action for action in plan.actions if action.name == booking_sources[booking.name]['action_id'])
        blocked = {name for block in plan.blocks for name in block.goal_map.values()}
        past = intent.scenario.config.get('past_until_s', 0.)
        locked = {row['name'] for row in intent.scenario.config.get('locked_actions', [])}
        if (actual.locked or actual.name in locked or actual.start_s < past or goal.name in blocked
                or actual.duration_s != goal.duration_s):
            raise PlannerError('SHARED_CONTACT_UNSUPPORTED', 'Нужен самостоятельный будущий незакреплённый контакт фиксированной длительности', **item)
        quantum, duration = intent.scenario.time_quantum_s, goal.duration_s
        windows = [(max(window.start_s, past), min(window.end_s, intent.scenario.horizon_s)) for window in goal.windows]
        if not windows:
            windows = [(past, intent.scenario.horizon_s)]
        anchors = {row.get_end_s() for row in reserved}
        for resource in booking.resources:
            anchors.update(start for start, _ in capacity.windows.get(resource, []))
        candidates = set()
        for left, right in windows:
            for anchor in anchors | {left}:
                if anchor < left or anchor + duration > right:
                    continue
                ratio = anchor / quantum
                if not math.isfinite(ratio):
                    raise PlannerError('CONTACT_TIME_RANGE', 'Время контакта не представимо на заданной сетке')
                tick = math.ceil(ratio)
                start = tick * quantum
                if start < anchor:
                    start = (tick + 1) * quantum
                if start + duration <= right:
                    candidates.add(start)
        accepted = None
        for start in sorted(candidates):
            if control_check is not None:
                control_check()
            if report['candidate_checks'] >= policy['max_checks']:
                report['failure_reason'] = 'candidate_budget_exhausted'
                return None, report
            candidate = booking.clone(); candidate.start_s = start
            report['candidate_checks'] += 1
            if not capacity.violations([*reserved, candidate]):
                accepted = candidate
                break
        if accepted is None:
            report['failure_reason'] = 'no_placement_in_greedy_order'
            return None, report
        reserved.append(accepted)
        goal.windows = [TimeWindow(name='shared-' + goal.name, start_s=accepted.start_s, end_s=accepted.get_end_s())]
        report['placements'].append({**item, 'start_s': accepted.start_s, 'duration_s': duration})
    report['status'] = 'VALID'
    return replacements, report
