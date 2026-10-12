"""Общие L2 предпочтения и отдельная L1 цель: один искусственный scan, без solver/физики.

Правило можно включить в snapshot.config.constraints или PlanNode.constraints.
Результат показывает пользовательское предпочтение, не научную ценность/риск.
Полный контракт и GUI путь: docs/planning/SOFT_CONSTRAINTS.md.
"""

import json

from mission_planner.domain import Action, ConstraintSpec
from mission_planner.domain.preferences import bind_preference, preference_report


def example():
    """Отчёт вычисляется по явной формуле; число .25 — выбранная здесь политика."""
    constraint = ConstraintSpec(name='prefer-start', kind='soft', expression={
        'kind': 'formula', 'goal_ids': ['scan'], 'source': 'start >= 120', 'unsatisfied_suitability': .25},
        units={'start': 's', 'suitability': '1'}, owner='Автор учебного примера', approval_state='draft')
    action = Action(name='scan', goal_id='scan', kind='science_scan', target_id='synthetic',
                    start_s=100., duration_s=20., resources=['synthetic-station'])
    bound = bind_preference(constraint, {'scan': 'scan'}, reference='tutorial:prefer-start')
    objective = {'name': 'preferences', 'source': 'planning', 'metric': 'negative_log_suitability',
                 'direction': 'min', 'unit': '1'}
    return {'constraint': constraint.to_dict(), 'objective': objective,
            'report': preference_report([bound], [action])}


if __name__ == '__main__':
    print(json.dumps(example(), ensure_ascii=False, indent=2))
