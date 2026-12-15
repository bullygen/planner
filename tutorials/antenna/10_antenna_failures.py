"""Antennaarray результаты L3/L4 для L1: конфигурация именованных отказов через MSB.

main сохраняет две альтернативы для одной учебной цели, без запуска расчёта.
По умолчанию задаётся недоступность наблюдений станции на уровне L3. Для
переданного intent с явно включённым научным профилем задаётся scan_failure L4.
Вероятности примера не являются измеренными данными о надёжности станции.
"""

import json
from astropy.time import Time, TimeDelta

from planner.runtime.fidelity import validate_assessment
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.twin.antenna.antenna_failures import failure_catalogue
from planner.presets.antenna import network_scan_program


def build_antenna_input(*, seed=42, scan_count=8):
    """Учебная сеть из трёх синтетических станций с одинаковыми приводами."""
    station = {
        "initial_state": {"az_deg": 180., "el_deg": 45.},
        "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
        "min_elevation_deg": 10.,
        "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
        "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5.,
        "settle_s": 2.,
    }
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5.,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
    }
    # Максимизируем время сканов и охват целей, минимизируем суммарное время станций.
    return network_scan_program(
        seed=seed, scan_count=scan_count, duration_s=25., config=config,
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=float(scan_count * 120 + 60), time_quantum_s=5.,
        station=station, locations_deg=[(-20, 40), (0, 55), (30, 45)], altitude_m=100.,
        offsets_rad_dec_deg=[(-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)],
    )


def main(intent=None):
    """Сохранить альтернативы без изменения входа и не включать научную модель неявно."""
    original = build_antenna_input(scan_count=1) if intent is None else intent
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
