"""Один сетевой скан с полной ARIADNA и явно заданными учебными ошибками.

make_intent создаёт только вход. Расчёт выполняется вызовом MissionPlanner.evaluate.
Координаты и скорости взяты из примера CFX внешней ARIADNA; параметры привода,
шума и априорного распределения здесь задают учебный опыт, не паспорт сети.
"""
import argparse
import json
import math
from pathlib import Path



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


def make_intent(ephemeris_path, eop_path=None, *, seed=42):
    """Вернуть ExperimentIntent; требуются локальные JPL и EOP с каталогами ARIADNA."""
    ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
    if not ephemeris.is_file():
        raise ValueError('ephemeris_path должен указывать на файл JPL')
    if eop_path is None:
        import ariadna_data
        eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
    eop = Path(eop_path).expanduser().resolve(strict=True)
    intent = build_antenna_input(seed=seed, scan_count=1)
    scene = intent.scenario
    scene.epoch_utc = '2014-04-23T13:00:00Z'
    scene.profile.observation, scene.profile.science = 'eop', 'fisher'
    source = scene.config['sources'][0]
    source.update(ra_rad=math.radians(137.2920483250), dec_rad=math.radians(1.3598938083))
    scene.config['sources'] = [source]
    for goal in intent.goals.get_items():
        goal.target_id = source['source_id']
    stations = [
        ('BADARY', [-838200.9324, 3865751.5664, 4987670.908], [-.02696, -.00142, -.0035], -.004, 54466., 'AZEL'),
        ('KALYAZIN', [2731190.445, 2126198.279, 5339535.645], [0., 0., 0.], 0., 51544.5, 'AZEL'),
        ('HARTRAO', [5085442.7712, 2668263.7038, -2768696.8294], [-.0011, .0195, .01621], 6.692, 54466., 'EQUA'),
    ]
    parameters = {}
    for station, (name, xyz, velocity, axis, epoch, mount) in zip(scene.config['stations'], stations, strict=True):
        station['ecef_m'] = xyz
        station['clock_noise'] = {'random_walk_s2_per_s': 1e-26, 'integrated_walk_s2_per_s3': 1e-33}
        station['wet_turbulence'] = {'cn_m_minus_one_third': 1e-7, 'height_m': 1000.,
                                    'wind_enu_m_s': [5., 0., 0.], 'quadrature_order': 16}
        parameters[station['station_id']] = {
            'name': name, 'velocity_m_per_year': velocity, 'coordinate_epoch_mjd': epoch,
            'axis_offset_m': axis, 'mount': mount,
        }
    scales = [1e-8, 1e-8, 1e-4, 1e-10, 1e-10, 1e-13, 1e-13, .01, .01, .01]
    diagonal = [1e4] * 3 + [100.] * 4 + [1.] * 3
    scene.config['science'] = {
        'parameter_scales': scales, 'true_parameter_offsets': [0.] * len(scales),
        'delay_sigma_ps': 20.,
        'prior_covariance_scaled': [[value if i == j else 0. for j in range(len(scales))]
                                    for i, value in enumerate(diagonal)],
        'delay_model': {
            'engine': 'ariadna', 'ephemeris_path': str(ephemeris), 'eop_path': str(eop),
            'stations': parameters, 'block_s': 30., 'degree': 5, 'sample_s': 6.,
            'derivative_steps': {'xp_rad': 1e-7, 'yp_rad': 1e-7, 'ut1_s': .1},
        },
    }
    # Сохраняем критерии расписания: пример не объявляет точность prior научным выигрышем.
    intent.provenance.update(purpose='explicit_ariadna_api_example', production_configuration=False,
        station_inputs='upstream ARIADNA CFX example; KALYAZIN zero velocity makes its reference epoch immaterial',
        stochastic_inputs='synthetic clock, wet atmosphere and measurement errors')
    return intent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris', type=Path, required=True)
    parser.add_argument('--eop', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--run', action='store_true', help='Выполнить L2/L3 и полную ARIADNA через Python API')
    args = parser.parse_args()
    intent = make_intent(args.ephemeris, args.eop)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + '\n')
    if args.run:
        from mission_planner.app.manipulator import MissionPlanner
        from mission_planner.domain import MissionProject
        project = MissionProject(name='eop-example')
        project.add_item(intent)
        result = MissionPlanner(project).evaluate(intent)
        args.output.with_suffix('.result.json').write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        assert result.feasible and result.science is not None
    print(args.output)


if __name__ == '__main__':
    main()
