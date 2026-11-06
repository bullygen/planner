"""Explicit order of complete SVLBI batches, shared by search and validation."""

from copy import deepcopy

from mission_planner.domain import Violation
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest

EVIDENCE = 'svlbi:complete-batch-order'


def rebind_order(scenario, mapping):
    """Translate fixed-session goal IDs without changing its saved source context."""
    if not scenario.config.get('svlbi_batch_order'):
        return
    try:
        scenario.config['svlbi_batch_order'] = {
            group: {**deepcopy(row), 'anchors': [mapping[key] for key in row['anchors']],
                    'goal_ids': {mapping[anchor]: [mapping[key] for key in members]
                                 for anchor, members in row['goal_ids'].items()}}
            for group, row in scenario.config['svlbi_batch_order'].items()}
        rules = []
        for rule in scenario.config.get('constraints', []):
            marker = generated_order_rule(rule)
            if marker:
                expression = rule['expression']
                rule = order_rule(marker['group'], mapping[marker['before_anchor']], mapping[marker['after_anchor']],
                                  mapping[expression['before']], mapping[expression['after']], rule['approval_state'])
            rules.append(rule)
        scenario.config['constraints'] = rules
    except (KeyError, TypeError) as error:
        raise PlannerError('SVLBI_ORDER_INVALID', 'Порядок сеанса содержит неизвестные ссылки') from error


def order_rule(group, before_anchor, after_anchor, before_goal, after_goal, approval):
    return {'name': 'svlbi-order-' + digest([group, before_anchor, after_anchor])[:16],
            'kind': 'hard', 'owner': 'scenario', 'approval_state': approval,
            'units': {'min_gap_s': 's'}, 'evidence_refs': [EVIDENCE],
            'generated_svlbi_order': {'group': group, 'before_anchor': before_anchor, 'after_anchor': after_anchor},
            'expression': {'kind': 'precedence', 'before': before_goal, 'after': after_goal, 'min_gap_s': 0.}}


def generated_order_rule(rule):
    """Recognize only the exact owned schema; user-edited constraints are preserved."""
    if not isinstance(rule, dict):
        return None
    marker, expression = rule.get('generated_svlbi_order'), rule.get('expression')
    if not isinstance(marker, dict) or not isinstance(expression, dict):
        return None
    if set(marker) != {'group', 'before_anchor', 'after_anchor'} or any(
            not isinstance(value, str) or not value for value in marker.values()):
        return None
    if any(not isinstance(expression.get(key), str) or not expression[key] for key in ('before', 'after')):
        return None
    expected = order_rule(marker['group'], marker['before_anchor'], marker['after_anchor'],
                          expression['before'], expression['after'], rule.get('approval_state'))
    return marker if rule == expected else None


def regenerated_order_rule(rule, variables):
    marker = generated_order_rule(rule)
    if marker is None:
        return False
    anchors = {spec.get('goal_id') for spec in variables if spec.get('kind') == 'svlbi_batch_priority'
               and spec.get('order_id') == marker['group']}
    return {marker['before_anchor'], marker['after_anchor']} <= anchors


def realized_order(schedule, anchors, *, allow_pending=False, expected_members=None, deferred_goal_ids=()):
    """Infer chronological ranks from complete action spans, including all services."""
    spans = []
    actions = {}
    for action in schedule.actions:
        actions.setdefault(action.goal_id, []).append(action)
    started = set()
    for anchor in anchors:
        goals = [g for g in schedule.goals.get_items() if g.parameters.get('batch_anchor_goal_id') == anchor]
        actual_ids = {g.name for g in goals}
        ids = expected_members[anchor] if expected_members is not None else actual_ids
        deferred = set(ids).intersection(deferred_goal_ids)
        if (not ids or anchor not in ids or actual_ids - set(ids) or
                not allow_pending and set(ids) - actual_ids - deferred):
            raise PlannerError('SVLBI_ORDER_INVALID', 'В порядке указан отсутствующий batch', anchor=anchor)
        members = [a for key in ids for a in actions.get(key, [])]
        if any(len(actions.get(key, [])) > 1 for key in ids):
            raise PlannerError('SVLBI_ORDER_INVALID', 'Дублирующее действие в batch', anchor=anchor)
        if members:
            started.add(anchor)
        if len(members) != len(ids):
            if allow_pending or not members and set(ids) <= deferred:
                continue
            raise PlannerError('SVLBI_ORDER_INCOMPLETE', 'L2 не исполнил полный batch', anchor=anchor)
        spans.append((min(a.start_s for a in members), max(a.get_end_s() for a in members), anchor))
    spans.sort()
    if any(before[1] > after[0] + 1e-8 for before, after in zip(spans, spans[1:])):
        raise PlannerError('SVLBI_ORDER_OVERLAP', 'Пачки выбранного порядка перемешаны во времени')
    return [row[2] for row in spans], started


def order_violations(schedule, *, allow_pending=False):
    if schedule.scenario.scenario != 'svlbi':
        return []
    declared = schedule.scenario.config.get('svlbi_batch_order', {})
    if not isinstance(declared, dict):
        return [Violation(name='svlbi-order', code='SVLBI_ORDER_INVALID', message='Нужны именованные порядки batch')]
    errors, used = [], set()
    deferred = set()
    if schedule.scenario.profile.scheduler == 'svlbi_windows':
        for window in schedule.scenario.config.get('session_windows', []):
            if window['start_s'] >= schedule.scenario.horizon_s:
                deferred.update(window['goal_ids'])
    for group, row in declared.items():
        try:
            anchors = row.get('anchors') if isinstance(row, dict) else None
            members = row.get('goal_ids') if isinstance(row, dict) else None
            if (not isinstance(group, str) or not group or not isinstance(anchors, list) or len(anchors) < 2 or
                    any(not isinstance(anchor, str) or not anchor for anchor in anchors) or
                    len(set(anchors)) != len(anchors) or used.intersection(anchors) or
                    not isinstance(members, dict) or set(members) != set(anchors) or
                    any(not isinstance(ids, list) or not ids or any(not isinstance(key, str) or not key for key in ids)
                        or len(set(ids)) != len(ids) for ids in members.values())):
                raise PlannerError('SVLBI_ORDER_INVALID', 'Нужны непересекающиеся группы разных batch')
            used.update(anchors)
            realized, started = realized_order(schedule, anchors, allow_pending=allow_pending,
                                               expected_members=members, deferred_goal_ids=deferred)
            expected = [anchor for anchor in anchors if anchor in realized]
            if realized != expected or ((allow_pending or deferred) and any(
                    anchor in started and any(previous not in realized for previous in anchors[:index])
                    for index, anchor in enumerate(anchors))):
                raise PlannerError('SVLBI_ORDER_CHANGED', 'Расписание изменило выбранный порядок batch')
        except PlannerError as error:
            errors.append(Violation(name='svlbi-order-' + str(group), code=error.code, message=str(error)))
    return errors
