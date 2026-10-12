"""Общий L2: заданные временные правила, без solver, SOAP и физического сценария.

Тот же ConstraintSpec включается в snapshot.config.constraints либо PlanNode.
Полный путь пользователя и область действия: docs/planning/HARD_CONSTRAINTS.md.
"""

import json

from mission_planner.domain import ConstraintSpec
from mission_planner.domain.formula_constraints import bind_formula, formula_satisfied
from mission_planner.domain.precedence import precedence_satisfied, validate_precedence


def example():
    """Локальное начало узла и разрыв в секундах не меняются из-за сетки GDS."""
    constraint = ConstraintSpec(name='start-in-node', kind='hard', approval_state='released',
        expression={'kind': 'formula', 'goal_ids': ['local-scan'], 'source': 'start == 2'},
        units={'start': 's', 'duration': 's'})
    bound = bind_formula(constraint, {'local-scan': 'scan-0'}, reference='tutorial:node', origin_s=14.)
    allowed = formula_satisfied(bound, start_s=16., duration_s=2.5, parameters={})
    relation = ConstraintSpec(name='gap', kind='hard', approval_state='released',
        expression={'kind': 'precedence', 'before': 'scan-0', 'after': 'scan-1',
                    'min_gap_s': .5, 'max_gap_s': .5},
        units={'min_gap_s': 's', 'max_gap_s': 's'})
    expression = validate_precedence(relation, {'scan-0', 'scan-1'})
    pair_allowed = precedence_satisfied(expression, 16., 2.5, 19.)
    assert allowed and pair_allowed
    return {'formula': constraint.to_dict(), 'precedence': relation.to_dict(),
            'global_start_s': 16., 'node_origin_s': 14., 'duration_s': 2.5,
            'next_start_s': 19., 'formula_satisfied': allowed, 'precedence_satisfied': pair_allowed}


if __name__ == '__main__':
    print(json.dumps(example(), ensure_ascii=False, indent=2))
