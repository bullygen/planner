"""Antennaarray L3/L4 → L1: конфигурация именованных отказов через MSB.

main сохраняет две альтернативные страты для одной учебной цели, без запуска
GDS, L3/L4, Monte Carlo или обучения. Вероятности примера не являются данными
о надёжности станции. Оценка на сервере: planner.assess(plan, **assessment).
"""

import json

from mission_planner.app.fidelity import validate_assessment
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.twin.antenna.antenna_failures import failure_catalogue
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    """Показать goal selector и сохранение альтернатив, не изменяя исходную задачу."""
    original = demo_intent(scan_count=1)
    project = MissionProject(name='antenna-failure-tutorial')
    project.add_item(original)
    planner = MissionPlanner(project)
    assessment = {'configuration': {'seed': 53, 'samples_per_stratum': 10,
        'fault_strata': [
            {'name': 'nominal', 'probability': .8, 'failures': []},
            {'name': 'scan-loss', 'probability': .2, 'failures': [
                {'type': 'scan_failure', 'goal_ids': [original.goals.get_items()[0].name]}]}]}}
    configured = original.clone()
    configured.name = 'antenna-with-failures'
    configured.scenario.config['robustness'] = assessment
    validate_assessment(configured.scenario, planner.registry, assessment)
    result = planner.configure(project, entity=configured.to_dict())
    assert 'robustness' not in original.scenario.config
    return {'configured': result.name, 'assessment': assessment, 'registry': failure_catalogue(),
            'next_step': 'Получить проверенный план и на сервере вызвать planner.assess(plan, **assessment)'}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
