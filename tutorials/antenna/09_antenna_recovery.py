"""результаты L2–L4 для L1 antennaarray: настройка альтернативных событий через MSB.

Пример только сохраняет и проверяет конфигурацию трёх синтетических станций.
Не запускает GDS, физический прогноз, научный ансамбль или обучение.
Для готового проверенного плана вызов: planner.assess(plan, **assessment).
"""

import json

from planner.runtime.fidelity import validate_assessment
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.presets.antenna import build_antenna_input


def main():
    """Сохранить политику в новой задаче, не меняя оригинал и не выполняя её."""
    original = build_antenna_input(scan_count=1)
    project = MissionProject(name='antenna-recovery-tutorial')
    project.add_item(original)
    planner = MissionPlanner(project)
    assessment = {'configuration': {
        'mode': 'antenna_recovery', 'seed': 53,
        'cases': [{'name': 'перерыв наблюдений', 'probability': 1.,
                   'event': {'type': 'station_outage',
                             'station_ids': [original.snapshot.config['stations'][0]['station_id']],
                             'at_utc': '2026-10-09T00:00:30Z', 'end_utc': '2026-10-09T00:00:40Z'}}],
        'science_requirements': [{'metric': 'sigma_ut1_s', 'relation': 'max', 'threshold': .1, 'unit': 'ms'}]}}
    configured = original.clone()
    configured.name = 'antenna-with-recovery'
    configured.snapshot.config['robustness'] = assessment
    validate_assessment(configured.snapshot, planner.registry, assessment)
    result = planner.configure(project, entity=configured.to_dict())
    assert 'robustness' not in original.snapshot.config
    return {'configured': result.name, 'assessment': assessment,
            'next_step': 'На сервере получить проверенный план; затем planner.assess(plan, **assessment)'}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
