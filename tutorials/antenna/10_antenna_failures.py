"""Antennaarray L3/L4 → L1: конфигурация именованных отказов через MSB.

main сохраняет две альтернативы для одной учебной цели, без запуска расчёта.
По умолчанию задаётся недоступность наблюдений станции на уровне L3. Для
переданного intent с явно включённым научным профилем задаётся scan_failure L4.
Вероятности примера не являются измеренными данными о надёжности станции.
"""

import json
from astropy.time import Time, TimeDelta

from mission_planner.app.fidelity import validate_assessment
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.twin.antenna.antenna_failures import failure_catalogue
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main(intent=None):
    """Сохранить альтернативы без изменения входа и не включать научную модель неявно."""
    original = demo_intent(scan_count=1) if intent is None else intent
    project = MissionProject(name='antenna-failure-tutorial')
    project.add_item(original)
    planner = MissionPlanner(project)
    if original.scenario.profile.observation:
        failure = {'type': 'scan_failure', 'goal_ids': [original.goals.get_items()[0].name]}
        name = 'scan-loss'
    else:
        epoch = Time(original.scenario.epoch_utc, scale='utc')
        failure = {'type': 'station_outage',
            'station_ids': [original.scenario.config['stations'][0]['station_id']],
            'at_utc': (epoch + TimeDelta(60, format='sec')).utc.isot + 'Z',
            'end_utc': (epoch + TimeDelta(90, format='sec')).utc.isot + 'Z'}
        name = 'station-observation-outage'
    assessment = {'configuration': {'seed': 53, 'samples_per_stratum': 10,
        'fault_strata': [
            {'name': 'nominal', 'probability': .8, 'failures': []},
            {'name': name, 'probability': .2, 'failures': [failure]}]}}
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
