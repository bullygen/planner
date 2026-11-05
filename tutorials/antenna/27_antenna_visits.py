"""L2 antennaarray: настраиваемые правила посещений в новой версии задачи MSB.

Только конфигурация трёх синтетических целей. GDS, L3/L4, каталоги и обучение
не запускаются. Пороги примера иллюстрируют политику, не паспорт станции.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ConstraintSpec, MissionProject
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import compile_visit_rules
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    """Задать min/max revisit одного источника и сохранить исходный intent."""
    original = demo_intent(scan_count=3)
    project = MissionProject(name='antenna-visit-tutorial')
    project.add_item(original)
    planner = MissionPlanner(project)
    configured = original.clone()
    configured.name = 'antenna-with-visits'
    source_id = configured.goals.get_items()[0].target_id
    constraint = ConstraintSpec(name='source-revisit', kind='hard',
        expression={'kind': 'antenna_visit', 'source_ids': [source_id],
                    'min_revisit_s': 60., 'max_revisit_s': 300., 'max_consecutive': 2,
                    'include_horizon_edges': False},
        units={'min_revisit_s': 's', 'max_revisit_s': 's', 'max_consecutive': '1'},
        owner='Автор учебного примера', evidence_refs=['docs/scenarios/antenna/ANTENNA_VISITS.md'], approval_state='draft',
        violation_codes=['ANTENNA_REVISIT_MIN', 'ANTENNA_REVISIT_MAX', 'ANTENNA_SECTOR_CONSECUTIVE'])
    configured.scenario.config.setdefault('constraints', []).append(constraint.to_dict())
    rules = compile_visit_rules(configured.scenario)
    assert rules[-1].members == frozenset({source_id})
    result = planner.configure(project, entity=configured.to_dict())
    assert not original.scenario.config.get('constraints')
    return {'configured': result.name, 'constraint': constraint.to_dict(),
            'next_step': 'Построить или исправить расписание через обычный L2; затем проверить и исполнить L3/L4 на сервере'}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
