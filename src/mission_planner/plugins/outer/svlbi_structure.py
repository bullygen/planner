"""L1 КРСДБ: exact scan count from an explicitly supplied batch pool.

Keep a chronological prefix, its services and complete-triplet calibrations.
Foreign rules and protected work cannot silently disappear with that prefix.
"""

from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.svlbi_decisions import batch_members, require_unprotected

KIND = 'svlbi_scan_count'
SEQUENCE_EVIDENCE = 'vision_svlbi:scan-calibration'
KINDS = {'science_scan', 'service_scan', 'calibration_scan'}


def _contains(value, ids):
    if isinstance(value, str):
        return value in ids
    if isinstance(value, dict):
        return any(_contains(key, ids) or _contains(item, ids) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains(item, ids) for item in value)
    return False


def _composition(context, spec):
    members, scans = batch_members(context, spec)
    members = [g for g in members if g.kind in KINDS]
    by_id = {g.name: g for g in members}
    ordered = []
    calibrations = {}
    for index, scan in enumerate(scans):
        service_id = scan.parameters.get('service_goal_id')
        service = by_id.get(service_id) if isinstance(service_id, str) else None
        if (service is None or service.kind != 'service_scan' or
                service.parameters.get('services_goal_id') != scan.name):
            raise PlannerError('DECISION_BATCH_INVALID', 'Скан должен иметь взаимно связанное обслуживание')
        ordered.extend((service.name, scan.name))
        if index % 3 == 2:
            triplet = scans[index - 2:index + 1]
            ids = [g.parameters.get('calibration_goal_id') for g in triplet]
            if any(not isinstance(key, str) for key in ids):
                raise PlannerError('DECISION_BATCH_INVALID', 'Нужны явные ссылки калибровки полной тройки')
            calibration = by_id.get(ids[0])
            if (len(set(ids)) != 1 or calibration is None or calibration.kind != 'calibration_scan' or
                    calibration.parameters.get('calibrates_goal_ids') != [g.name for g in triplet]):
                raise PlannerError('DECISION_BATCH_INVALID', 'Полная тройка требует своей калибровки')
            support_id = calibration.parameters.get('service_goal_id')
            support = by_id.get(support_id) if isinstance(support_id, str) else None
            if (support is None or support.kind != 'service_scan' or
                    support.parameters.get('services_goal_id') != calibration.name):
                raise PlannerError('DECISION_BATCH_INVALID', 'У калибровки отсутствует связанное обслуживание')
            calibrations[index // 3] = calibration
            ordered.extend((support.name, calibration.name))
    if len(ordered) != len(set(ordered)) or set(ordered) != set(by_id):
        raise PlannerError('DECISION_BATCH_INVALID', 'В batch есть лишние или повторно используемые служебные цели')
    return members, scans, by_id, {name: index for index, name in enumerate(ordered)}, calibrations


def _keep(scans, by_id, count):
    ids = set()
    for scan in scans[:count]:
        ids.update((scan.name, scan.parameters['service_goal_id']))
    for index in range(2, count, 3):
        calibration = by_id[scans[index].parameters['calibration_goal_id']]
        ids.update((calibration.name, calibration.parameters['service_goal_id']))
    return ids


def _generated_rule(rule, ordered, scans, by_id):
    if not isinstance(rule, dict) or not isinstance(rule.get('expression'), dict):
        return False
    expression = rule.get('expression', {})
    pair = expression.get('before'), expression.get('after')
    if any(not isinstance(key, str) for key in pair):
        return False
    if rule.get('kind') != 'hard' or expression.get('kind') != 'precedence' or rule.get('owner') != 'scenario':
        return False
    if rule.get('generated_svlbi_gap') is True:
        before, after = by_id.get(pair[0]), by_id.get(pair[1])
        return (before is not None and after is not None and before.kind == after.kind == 'science_scan'
                and after.parameters['scan_index'] == before.parameters['scan_index'] + 1)
    if (rule.get('evidence_refs') != [SEQUENCE_EVIDENCE] or pair[0] not in ordered or pair[1] not in ordered or
            ordered[pair[1]] != ordered[pair[0]] + 1):
        return False
    expected = {'kind': 'precedence', 'before': pair[0], 'after': pair[1], 'min_gap_s': 0.}
    if by_id[pair[1]].kind in {'science_scan', 'calibration_scan'}:
        expected['max_gap_s'] = 0.
    return expression == expected


def _check_references(intent, removable, members, ordered, scans, by_id, variables):
    from mission_planner.scenarios.spacecraft.spacecraft_programs import labels
    from mission_planner.scenarios.svlbi_order import regenerated_order_rule
    for goal in members:
        if goal.name in removable and labels(goal)['critical']:
            raise PlannerError('LOCKED_PLAN', 'Диапазон числа сканов удаляет critical цель', goal=goal.name)
    for rule in intent.scenario.config.get('constraints', []):
        if (_contains(rule, removable) and not _generated_rule(rule, ordered, scans, by_id)
                and not regenerated_order_rule(rule, variables)):
            raise PlannerError('DECISION_REFERENCED_GOAL', 'Диапазон затрагивает цель пользовательского ограничения',
                               constraint=rule.get('name') if isinstance(rule, dict) else None)
    for goal in intent.goals.get_items():
        if goal.name not in by_id and _contains(goal.parameters, removable):
            raise PlannerError('DECISION_REFERENCED_GOAL', 'На удаляемую цель ссылается другая процедура', goal=goal.name)
    for variable in variables:
        ids = [variable.get('goal_id'), *variable.get('goal_ids', [])]
        if any(key in removable for key in ids):
            raise PlannerError('DECISION_INVALID', 'Другая переменная может потерять свою цель при выборе числа сканов')
    # Arbitrary config paths may contain references; don't reinterpret or remove them.
    for key, value in intent.scenario.config.items():
        if key == 'svlbi_batch_order' and isinstance(value, dict):
            rebuilt = {}
            for spec in variables:
                if spec['kind'] == 'svlbi_batch_priority':
                    rebuilt.setdefault(spec.get('order_id'), set()).add(spec.get('goal_id'))
            value = {group: ({field: item for field, item in row.items() if field not in {'anchors', 'goal_ids'}}
                             if isinstance(row, dict) and set(row.get('anchors', [])) == rebuilt.get(group) else row)
                     for group, row in value.items()}
        if key == 'session_windows':
            if (not isinstance(value, list) or any(not isinstance(row, dict) or
                    not isinstance(row.get('goal_ids'), list) for row in value)):
                raise PlannerError('DECISION_BATCH_INVALID', 'Окна сеанса должны явно перечислять goal_ids')
            value = [{field: item for field, item in row.items() if field != 'goal_ids'} for row in value]
        if key != 'constraints' and _contains(value, removable):
            raise PlannerError('DECISION_REFERENCED_GOAL', 'Конфигурация ссылается на удаляемые цели', field=key)


class SvlbiBatchCount:
    """Exact prefix count, preserving one-second services and complete triplets."""

    IMPLEMENTATION_FILES = {'timing': 'svlbi_decisions.py', 'sequence': '../../scenarios/svlbi_sequence.py',
                            'batch_order': '../../scenarios/svlbi_order.py',
                            'program_labels': '../../scenarios/spacecraft/spacecraft_programs.py'}

    def validate(self, intent, variables):
        if not any(spec['kind'] == KIND for spec in variables):
            return
        if intent.initial_schedule is not None:
            known = {g.name for g in intent.goals.get_items()}
            past = intent.scenario.config.get('past_until_s', 0.)
            if any((a.locked or a.start_s < past) and a.goal_id not in known for a in intent.initial_schedule.actions):
                raise PlannerError('LOCKED_PLAN', 'Зафиксированное действие должно иметь цель в исходной задаче')
        from mission_planner.plugins.scheduler.spacecraft.spacecraft_controls import prepare_controls
        intent = prepare_controls(intent)
        seen = set()
        for spec in variables:
            if spec['kind'] != KIND:
                continue
            members, scans, by_id, ordered, _ = _composition(intent, spec)
            require_unprotected(intent, members)
            bounds = spec.get('bounds')
            if (spec.get('type') != 'int' or not isinstance(bounds, list) or len(bounds) != 2 or
                    any(type(v) is not int for v in bounds) or not 1 <= bounds[0] < bounds[1] <= len(scans) or
                    spec['goal_id'] in seen or any(g.optional for g in members)):
                raise PlannerError('DECISION_INVALID', 'Нужны type=int, bounds внутри полного пула и обязательные цели batch')
            seen.add(spec['goal_id'])
            removable = set(by_id) - _keep(scans, by_id, bounds[0])
            _check_references(intent, removable, members, ordered, scans, by_id, variables)

    def apply(self, intent, spec, value):
        # Cross-variable references are validated with the complete vector in
        # validate/finalize. No goals are removed at this assignment stage.
        members, scans, _, _, _ = _composition(intent, spec)
        require_unprotected(intent, members)
        if type(value) is not int or not spec['bounds'][0] <= value <= spec['bounds'][1]:
            raise PlannerError('DECISION_INVALID', 'Число сканов должно быть целым внутри bounds')
        if not 1 <= value <= len(scans):
            raise PlannerError('DECISION_INVALID', 'Число сканов вне исходного пула')
        intent.decisions.setdefault('svlbi_batch_counts', {})[spec['goal_id']] = {'count': value}

    def finalize(self, intent, variables):
        """Materialize the selected structure after all ordinary value changes."""
        if not any(spec['kind'] == KIND for spec in variables):
            return
        from mission_planner.plugins.scheduler.spacecraft.spacecraft_controls import prepare_controls
        clean = prepare_controls(intent)
        if clean is not intent:
            intent.set({'goals': clean.goals, 'scenario': clean.scenario})
        for spec in variables:
            if spec['kind'] != KIND:
                continue
            members, scans, by_id, ordered, _ = _composition(intent, spec)
            record = intent.decisions['svlbi_batch_counts'][spec['goal_id']]
            count = record['count']
            kept = _keep(scans, by_id, count)
            removed = set(by_id) - kept
            _check_references(intent, removed, members, ordered, scans, by_id, variables)
            rules = []
            for rule in intent.scenario.config.get('constraints', []):
                from mission_planner.scenarios.svlbi_order import regenerated_order_rule
                if _contains(rule, removed) and (_generated_rule(rule, ordered, scans, by_id)
                                                or regenerated_order_rule(rule, variables)):
                    continue
                rules.append(rule)
            intent.scenario.config['constraints'] = rules
            if 'session_windows' in intent.scenario.config:
                intent.scenario.config['session_windows'] = [
                    {**row, 'goal_ids': [key for key in row['goal_ids'] if key not in removed]}
                    for row in intent.scenario.config['session_windows']]
            for scan in scans[:count]:
                if scan.parameters['scan_index'] // 3 >= count // 3:
                    scan.parameters.pop('calibration_goal_id', None)
            intent.goals = type(intent.goals)(name=intent.goals.name,
                items={g.name: g for g in intent.goals.get_items() if g.name not in removed})
            # Placement preferences are hints; removed targets cannot remain in them.
            for key in ('preferred_starts_s', 'preferred_gaps_s'):
                if isinstance(intent.decisions.get(key), dict):
                    intent.decisions[key] = {k: v for k, v in intent.decisions[key].items() if k not in removed}
            if 'omit_goal_ids' in intent.decisions:
                intent.decisions['omit_goal_ids'] = [key for key in intent.decisions['omit_goal_ids'] if key not in removed]
            if intent.initial_schedule is not None:
                from mission_planner.domain.plans import invalidate
                hint = intent.initial_schedule
                goals = {g.name: g for g in intent.goals.get_items()}
                hint.actions = [a for a in hint.actions if a.goal_id in goals]
                for action in hint.actions:
                    if action.goal_id in kept:
                        goal = goals[action.goal_id]
                        action.set({'parameters': deepcopy(goal.parameters), 'duration_s': goal.duration_s})
                hint.goals = intent.goals.clone()
                hint.scenario = intent.scenario.clone()
                invalidate(hint, name=hint.name, parent=hint.parent_ref)
            record.update(pool_size=len(scans), retained_goal_ids=sorted(kept), removed_goal_ids=sorted(removed),
                          calibration_count=count // 3)

    def activity(self, intent, spec):
        return {'status': 'ACTIVE'}

    def repaired(self, spec, evaluation, requested):
        members, scans = batch_members(evaluation.schedule, spec)
        ids = {g.name for g in members if g.kind in KINDS}
        actions = [a for a in evaluation.schedule.actions if a.goal_id in ids]
        if len(actions) != len(ids) or {a.goal_id for a in actions} != ids:
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не исполнил выбранный состав batch')
        by_id = {g.name: g for g in members if g.kind in KINDS}
        if any(action.kind != by_id[action.goal_id].kind for action in actions):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 изменил тип выбранного действия batch')
        realized = [a for a in actions if a.kind == 'science_scan']
        if sorted(a.parameters.get('scan_index', -1) for a in realized) != list(range(len(scans))):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил индексы выбранных сканов')
        return len(realized)
