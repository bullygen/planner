"""L2–L4 → L1 antennaarray: настройка альтернативных событий через MSB.

Пример только сохраняет и проверяет конфигурацию трёх синтетических станций.
Не запускает GDS, физический прогноз, научный ансамбль или обучение.
Для готового проверенного плана вызов: planner.assess(plan, **assessment).
"""

import json

from mission_planner.app.fidelity import validate_assessment
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    """Сохранить политику в новой задаче, не меняя оригинал и не выполняя её."""
    original = demo_intent(scan_count=1)
    project = MissionProject(name='antenna-recovery-tutorial')
    project.add_item(original)
    planner = MissionPlanner(project)
    assessment = {'configuration': {
        'mode': 'antenna_recovery', 'seed': 53,
        'cases': [{'name': 'перерыв наблюдений', 'probability': 1.,
                   'event': {'type': 'station_outage',
                             'station_ids': [original.scenario.config['stations'][0]['station_id']],
                             'at_utc': '2026-10-09T00:00:30Z', 'end_utc': '2026-10-09T00:00:40Z'}}],
        'science_requirements': [{'metric': 'sigma_ut1_s', 'relation': 'max', 'threshold': .1, 'unit': 'ms'}]}}
    configured = original.clone()
    configured.name = 'antenna-with-recovery'
    configured.scenario.config['robustness'] = assessment
    validate_assessment(configured.scenario, planner.registry, assessment)
    result = planner.configure(project, entity=configured.to_dict())
    assert 'robustness' not in original.scenario.config
    return {'configured': result.name, 'assessment': assessment,
            'next_step': 'На сервере получить проверенный план; затем planner.assess(plan, **assessment)'}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
