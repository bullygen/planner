"""L1 random-key permutations of complete source/service/calibration batches."""

from collections import defaultdict
import math

from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.svlbi_decisions import require_unprotected
from mission_planner.plugins.outer.svlbi_structure import _composition
from mission_planner.scenarios.svlbi_order import generated_order_rule, order_rule, realized_order

KIND = 'svlbi_batch_priority'


def groups(variables):
    result = defaultdict(list)
    for spec in variables:
        if spec['kind'] == KIND:
            group = spec.get('order_id')
            if not isinstance(group, str) or not group:
                raise PlannerError('DECISION_INVALID', 'Порядок batch требует непустой order_id')
            result[group].append(spec)
    return result


class SvlbiBatchOrder:
    """Lower keys go first; deterministic ties use anchor ID, never source priority."""

    finalize_priority = 100

    IMPLEMENTATION_FILES = {'structure': 'svlbi_structure.py', 'batch': 'svlbi_decisions.py',
        'contract': '../../scenarios/svlbi_order.py', 'sequence': '../../scenarios/svlbi_sequence.py',
        'precedence': '../../domain/precedence.py'}

    def validate(self, intent, variables):
        used = set()
        for group, specs in groups(variables).items():
            if len(specs) < 2:
                raise PlannerError('DECISION_INVALID', 'Для порядка нужны хотя бы два batch одной группы')
            approvals = set()
            for spec in specs:
                members, scans, _, _, _ = _composition(intent, spec)
                require_unprotected(intent, members)
                bounds = spec.get('bounds')
                if (spec.get('type', 'float') != 'float' or not isinstance(bounds, list) or
                        bounds != [0., 1.] or any(type(value) not in (int, float) for value in bounds) or
                        spec['goal_id'] in used or any(g.optional for g in members) or
                        len({g.target_id for g in scans}) != 1):
                    raise PlannerError('DECISION_INVALID', 'Нужны float [0,1], разные обязательные batch одного источника каждый')
                used.add(spec['goal_id'])
                approval = spec.get('approval_state', 'draft')
                if approval not in {'draft', 'reviewed', 'released'}:
                    raise PlannerError('DECISION_INVALID', 'Неизвестное согласование порядка')
                if not intent.scenario.sandbox and approval != 'released':
                    raise PlannerError('CONSTRAINT_UNRELEASED', 'Production требует согласованного порядка batch')
                approvals.add(approval)
            if len(approvals) != 1:
                raise PlannerError('DECISION_INVALID', 'У группы должно быть единое состояние согласования')
            existing = intent.scenario.config.get('svlbi_batch_order', {})
            if (not isinstance(existing, dict) or any(not isinstance(row, dict) or
                    not isinstance(row.get('anchors'), list) for row in existing.values())):
                raise PlannerError('DECISION_INVALID', 'Повреждён существующий порядок batch')
            anchors = {spec['goal_id'] for spec in specs}
            if group in existing and set(existing[group]['anchors']) != anchors:
                raise PlannerError('DECISION_INVALID', 'Повторный поиск должен сохранять состав существующей группы')
            if any(anchors.intersection(row.get('anchors', [])) for key, row in existing.items() if key != group):
                raise PlannerError('DECISION_INVALID', 'Batch уже участвует в другой группе порядка')

    def apply(self, intent, spec, value):
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise PlannerError('DECISION_INVALID', 'Приоритет порядка должен лежать в [0,1]')
        intent.decisions.setdefault('svlbi_batch_priorities', {}).setdefault(spec['order_id'], {})[spec['goal_id']] = value

    def finalize(self, intent, variables):
        """Create precedence after scan-count changes; preserve physical goal contracts."""
        for group, specs in groups(variables).items():
            raw = intent.decisions['svlbi_batch_priorities'][group]
            anchors = sorted((spec['goal_id'] for spec in specs), key=lambda key: (raw[key], key))
            boundaries, members, targets = {}, {}, []
            for anchor in anchors:
                _, scans, _, ordered, _ = _composition(intent, {'kind': KIND, 'goal_id': anchor})
                chain = sorted(ordered, key=ordered.get)
                members[anchor] = chain
                boundaries[anchor] = chain[0], chain[-1]
                targets.append(scans[0].target_id)
            approval = specs[0].get('approval_state', 'draft')
            rules = [rule for rule in intent.scenario.config.get('constraints', [])
                     if not ((marker := generated_order_rule(rule)) and marker['group'] == group)]
            for before, after in zip(anchors, anchors[1:]):
                rules.append(order_rule(group, before, after, boundaries[before][1], boundaries[after][0], approval))
            intent.scenario.config['constraints'] = rules
            existing = intent.scenario.config.setdefault('svlbi_batch_order', {}).get(group, {})
            intent.scenario.config['svlbi_batch_order'][group] = {**existing, 'anchors': anchors, 'goal_ids': members}
            # Canonical values make equivalent permutations share evaluation/cache identity.
            intent.decisions['svlbi_batch_priorities'][group] = {anchor: i / (len(anchors) - 1)
                                                               for i, anchor in enumerate(anchors)}
            intent.decisions.setdefault('svlbi_target_sequence', {})[group] = targets
            if intent.initial_schedule is not None:
                from mission_planner.domain.plans import invalidate
                hint = intent.initial_schedule
                hint.scenario = intent.scenario.clone()
                invalidate(hint, name=hint.name, parent=hint.parent_ref)

    def activity(self, intent, spec):
        return {'status': 'ACTIVE'}

    def repaired(self, spec, evaluation, requested):
        try:
            anchors = evaluation.schedule.scenario.config['svlbi_batch_order'][spec['order_id']]['anchors']
            actual, _ = realized_order(evaluation.schedule, anchors,
                expected_members=evaluation.schedule.scenario.config['svlbi_batch_order'][spec['order_id']]['goal_ids'])
            if actual != anchors:
                raise PlannerError('SVLBI_ORDER_CHANGED', 'L2 изменил порядок')
            return actual.index(spec['goal_id']) / (len(actual) - 1)
        except (KeyError, ValueError, ZeroDivisionError) as error:
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил полный выбранный порядок batch') from error
