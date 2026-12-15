"""L2 antennaarray: настраиваемые правила посещений в новой версии задачи MSB.

Только конфигурация трёх синтетических целей. GDS, L3/L4, каталоги и обучение
не запускаются. Пороги примера иллюстрируют политику, не паспорт станции.
"""

import json

from planner import MissionPlanner
from planner.domain import ConstraintSpec, MissionProject
from planner.plugins.scheduler.antenna.antenna_visit_rules import compile_visit_rules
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


def main():
    """Задать min/max revisit одного источника и сохранить исходный intent."""
    original = build_antenna_input(scan_count=3)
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
        owner='Автор учебного примера', evidence_refs=['docs/planner/L2_scheduler/antenna/network.md'], approval_state='draft',
        violation_codes=['0066_ANTENNA_REVISIT_MIN', '0065_ANTENNA_REVISIT_MAX', '0068_ANTENNA_SECTOR_CONSECUTIVE'])
    configured.scenario.config.setdefault('constraints', []).append(constraint.to_dict())
    rules = compile_visit_rules(configured.scenario)
    assert rules[-1].members == frozenset({source_id})
    result = planner.configure(project, entity=configured.to_dict())
    assert not original.scenario.config.get('constraints')
    return {'configured': result.name, 'constraint': constraint.to_dict(),
            'next_step': 'Построить или исправить расписание через обычный L2; затем проверить и исполнить L3/L4 на сервере'}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, indent=2))
