"""Наземные сетевые сканы с полной ARIADNA и явно заданными учебными ошибками.

make_intent создаёт только вход. Расчёт выполняется вызовом MissionPlanner.evaluate.
Координаты и скорости взяты из примера CFX внешней ARIADNA; параметры привода,
шума и априорного распределения здесь задают учебный опыт, не паспорт сети.
"""
import argparse
import json
import math
from pathlib import Path



import erfa
from planner.errors import PlannerError
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
)
from planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Каталог источников, состав сети и длительности сканов."""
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
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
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
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def make_intent(ephemeris_path=None, eop_path=None, *, seed=42, file_refs=None):
    """Вернуть ExperimentIntent с локальными файлами или пятью закреплёнными ArtifactRef."""
    if file_refs is None:
        ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
        if not ephemeris.is_file():
            raise PlannerError('EXAMPLE_EPHEMERIS_REQUIRED', 'ephemeris_path должен указывать на файл JPL')
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        inputs = {'ephemeris_path': str(ephemeris), 'eop_path': str(Path(eop_path).expanduser().resolve(strict=True))}
    else:
        if ephemeris_path is not None or eop_path is not None:
            raise PlannerError('EXAMPLE_FILE_SOURCE', 'Выберите один способ передачи файлов ARIADNA')
        inputs = {'file_refs': file_refs}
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
            'engine': 'ariadna', **inputs,
            'stations': parameters, 'block_s': 30., 'degree': 5, 'sample_s': 6.,
            'derivative_steps': {'xp_rad': 1e-7, 'yp_rad': 1e-7, 'ut1_s': .1},
        },
    }
    # Сохраняем критерии расписания: пример не объявляет точность prior научным выигрышем.
    intent.provenance.update(purpose='explicit_ariadna_api_example', production_configuration=False,
        station_inputs='upstream ARIADNA CFX example; KALYAZIN zero velocity makes its reference epoch immaterial',
        stochastic_inputs='synthetic clock, wet atmosphere and measurement errors')
    return intent


def run_experiment(planner, project):
    """Сохранить каждую стадию и данные до применения априорной информации."""
    intent = project.get_item('antenna-demo')
    # aps:region observations v2
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements = planner.synthesize(execution, seed=42)
    # aps:node estimate
    estimate = planner.infer(measurements)
    # aps:end observations
    return checked, execution, measurements, estimate


def catalogue_experiment(store, project, *, ephemeris, eop, catalogue_file, programme_file):
    """Собрать выбранные пользователем сканы по координатам из таблицы ICRF3 S/X."""
    from astropy.time import Time
    from planner.physics.astrometry.icrf3 import ICRF3_SX_URL, parse_icrf3_sx
    from planner.plugins.scheduler.antenna.antenna_candidates import candidate_intent
    from planner.plugins.science.astrometry.ariadna_cfx import eop_window
    from planner.plugins.science.astrometry.ariadna_inputs import pin_files
    from planner.plugins.science.data_products import antenna_catalogue
    from planner.domain import ArtifactRef

    refs = pin_files(store, project.name, ephemeris=ephemeris, eop=eop)
    template = make_intent(file_refs=refs)
    programme_ref = store.put_artifact_file(project.name, programme_file, role='project-input', media_type='application/json')
    programme = json.loads(store.read_artifact(project.name, programme_ref))
    horizon = programme['horizon_s']
    if type(horizon) not in (float, int) or not math.isfinite(horizon) or horizon <= 0:
        raise PlannerError('EXAMPLE_HORIZON_INVALID', 'Горизонт программы должен быть положительным числом секунд')
    template.scenario.horizon_s = horizon
    # Короткий опыт: L2/L3 используют ПВЗ в начале сеанса. L4 читает полную таблицу.
    epoch = Time(template.scenario.epoch_utc, scale='utc')
    day = math.floor(epoch.mjd)
    day_length = (Time(day + 1, format='mjd', scale='utc') - Time(day, format='mjd', scale='utc')).to_value('s')
    if not math.isclose(day_length, 86400., rel_tol=0, abs_tol=1e-7):
        raise PlannerError('EXAMPLE_UT1_LEAP_SECOND', 'Для суток со вставной секундой нужна явная модель интерполяции UT1')
    _, _, rows = eop_window(store.artifact_path(project.name, ArtifactRef.from_dict(refs['eop'])), [day])
    pair = sorted((row for row in rows if float(row[3]) in (day, day + 1)), key=lambda row: float(row[3]))
    if len(pair) != 2:
        raise PlannerError('EXAMPLE_C04_PAIR_REQUIRED', 'Нужны соседние суточные значения C04')
    dt = epoch.mjd - day
    xp, yp, dut1 = ((1 - dt) * float(pair[0][k]) + dt * float(pair[1][k]) for k in (4, 5, 6))
    template.scenario.config['eop'] = {'xp_rad': math.radians(xp / 3600.), 'yp_rad': math.radians(yp / 3600.), 'dut1_s': dut1}
    template.provenance['station_geometry_eop'] = {'source_sha256': refs['eop']['sha256'], 'epoch_utc': template.scenario.epoch_utc,
        'mjd': [day, day + 1], 'method': 'linear C04 snapshot held over the short session'}
    table = store.put_artifact_file(project.name, catalogue_file, role='project-input', media_type='text/plain')
    if table.size_bytes > 8_000_000:
        raise PlannerError('ICRF3_INPUT_INVALID', 'Таблица ICRF3 S/X превышает допустимый размер 8 MB')
    sources = parse_icrf3_sx(store.read_artifact(project.name, table))
    ids = {entry['source_id'] for entry in programme['scan_intents']}
    catalogue = antenna_catalogue(name='selected-ICRF3', artifact=table, sources=[s for s in sources if s['source_id'] in ids],
        provenance={'url': ICRF3_SX_URL, 'sha256': table.sha256, 'source_count_in_table': len(sources)})
    intent = candidate_intent(template, catalogue, programme['scan_intents'])
    intent.name = template.name
    intent.provenance.update(catalogue_file=table.to_dict(), user_programme=programme_ref.to_dict())
    project.add_item(catalogue)
    project.add_item(intent)
    return intent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris', type=Path, required=True)
    parser.add_argument('--eop', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--icrf3', type=Path, help='Таблица небесных источников ICRF3 S/X для собственной программы')
    parser.add_argument('--programme', type=Path, help='JSON с horizon_s и явным списком scan_intents')
    parser.add_argument('--data-root', type=Path, help='Хранилище проекта и файлов программы. По умолчанию eop-data рядом с выходом.')
    run = parser.add_mutually_exclusive_group()
    run.add_argument('--run', action='store_true', help='Выполнить L2/L3 и полную ARIADNA через Python API')
    run.add_argument('--stages', action='store_true', help='Сохранить план, исполнение, задержки и оценку отдельных операций')
    args = parser.parse_args()
    if bool(args.icrf3) != bool(args.programme) or (args.data_root and not args.programme):
        parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', '--icrf3 и --programme задаются вместе; --data-root относится к этому режиму')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    store = project = None
    if args.programme:
        import uuid
        from planner.storage.local_project_store import ProjectStore
        if args.eop is None:
            import ariadna_data
            args.eop = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        store = ProjectStore(args.data_root or args.output.parent / 'eop-data')
        project = store.create('eop-' + uuid.uuid4().hex)
        intent = catalogue_experiment(store, project, ephemeris=args.ephemeris,
            eop=args.eop, catalogue_file=args.icrf3, programme_file=args.programme)
        store.save(project.name, project)
        args.output.with_suffix('.inputs.json').write_text(json.dumps({'project_id': project.name,
            'catalogue': intent.provenance['catalogue_file'], 'programme': intent.provenance['user_programme'],
            'file_refs': intent.scenario.config['science']['delay_model']['file_refs']}, indent=2))
    else:
        intent = make_intent(args.ephemeris, args.eop)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + '\n')
    if args.run or args.stages:
        from planner import MissionPlanner
        from planner.domain import MissionProject
        if project is None:
            project = MissionProject(name='eop-example')
            project.add_item(intent)
        with MissionPlanner(project, artifact_store=store) as planner:
            if args.stages:
                values = run_experiment(planner, project)
                result = {name: value.to_dict() for name, value in zip(('plan', 'execution', 'measurements', 'estimate'), values, strict=True)}
                args.output.with_suffix('.stages.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                result = planner.evaluate(intent)
                args.output.with_suffix('.result.json').write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
                assert result.feasible and result.science is not None
        if store is not None:
            store.save(project.name, project)
    print(args.output)


if __name__ == '__main__':
    main()
