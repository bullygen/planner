"""L2 antennaarray: настраиваемые правила посещений в новой версии задачи MSB.

Только конфигурация трёх синтетических целей. GDS, L3/L4, каталоги и обучение
не запускаются. Пороги примера иллюстрируют политику, не паспорт станции.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ConstraintSpec, MissionProject
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import compile_visit_rules


import math
import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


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
        owner='Автор учебного примера', evidence_refs=['docs/L2_scheduler/antenna/network.md'], approval_state='draft',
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
