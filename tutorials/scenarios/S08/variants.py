"""S08. Сопоставление двух экранов, поиск положения секции и независимый контроль оптики."""

import argparse
import json
import math
import os
from pathlib import Path

from planner import MissionPlanner
from planner.client.project_inputs import create_project, load_experiment, run_local_experiment
from planner.client.study import analyze, summarize, world_input
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.world_source import load_world_project


def reference_project(trial):
    """Положение и нормаль опорной секции заданы относительно корпуса той же установки."""
    from planner.presets.radiometer import right_section

    reference = MissionProject.from_dict(trial.to_dict())
    telescope = world_input(reference, component='spacecraft')
    section = right_section(telescope)
    section['position'][1] = 2.
    section['normal'] = [-1., 0., 0.]
    return reference


def compare(plan, execution, measurements, estimate, reference_plan, reference_execution,
            reference_measurements, reference_estimate, search=None):
    """Сравнить два исполнения одной программы. Разность равна рабочему значению минус опорное."""

    def commands(actions):
        fields = ('name', 'goal_id', 'kind', 'target_id', 'start_s', 'duration_s', 'resources', 'parameters')
        return [tuple(action[key] for key in fields) for action in actions]

    def screen(checked, twin, data, science):
        if checked['status'] != 'FEASIBLE' or not twin['success']:
            raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'Для сравнения нужны два подтверждённых исполнения SOAP')
        identity = checked['checked_hash']
        if (not identity or twin['schedule']['checked_hash'] != identity or data['schedule_hash'] != identity
                or science['provenance']['schedule_hash'] != identity
                or science['provenance']['measurement_hash'] != data['provenance']['measurement_hash']):
            raise PlannerError('SUNSHADE_RESULTS_MISMATCH', 'План, исполнение, измерения и оценка должны относиться к одному опыту')
        if commands(twin['executed_actions']) != commands(checked['actions']):
            raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'SOAP не подтвердил все команды плана')
        section = checked['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]
        peak = 'maximum_wheel_momentum_fraction'
        if twin['metric_units'].get(peak) != '1' or twin['metrics'].get(peak) is None:
            raise PlannerError('SUNSHADE_LOAD_MISSING', 'Нет безразмерной оценки нагрузки маховиков')
        row = next((sample for sample in twin['telemetry'] if 'torque_x' in sample), None)

        def vector(field, unit):
            keys = [field + '_' + axis for axis in 'xyz']
            if row is not None and all(twin['telemetry_units'].get(k) == unit and row.get(k) is not None for k in keys):
                return [row[k] for k in keys]

        metrics = science['metrics']
        result = {
            'Положение секции, м': section['position'],
            'Нормаль секции': section['normal'],
            load: twin['metrics'][peak],
            'Первый отсчёт SOAP, с': row['time_s'] if row else None,
            'Центр давления, м': vector('center_of_pressure', 'm'),
            'Момент, Н·м': vector('torque', 'N m'),
            'Записей измерений': len(data['records']),
            'Параметры определимы': metrics['identifiable'],
        }
        for key, title, unit in [('line_amplitude_sigma_jy', 'СКО амплитуды линии, Ян', 'Jy'),
                                 ('line_center_sigma_hz', 'СКО центра линии, Гц', 'Hz'),
                                 ('line_width_sigma_hz', 'СКО ширины линии, Гц', 'Hz'),
                                 ('worst_flux_sigma_jy', 'Наибольшее СКО потока, Ян', 'Jy')]:
            if key in metrics and science['metric_units'].get(key) == unit:
                result[title] = metrics[key]
        return result

    if (not plan['actions'] or commands(plan['actions']) != commands(reference_plan['actions'])
            or any(plan['scenario'][key] != reference_plan['scenario'][key] for key in ('epoch_utc', 'horizon_s'))):
        raise PlannerError('SUNSHADE_COMMANDS_MISMATCH', 'Для сравнения нужны одинаковые команды и интервалы')
    load = 'Пиковая доля кинетического момента маховиков'
    trial = screen(plan, execution, measurements, estimate)
    reference = screen(reference_plan, reference_execution, reference_measurements, reference_estimate)
    report = {
        'Команд': len(plan['actions']),
        'Опорный экран': reference,
        'Рабочий экран': trial,
        'Изменение пиковой доли': trial[load] - reference[load],
        'Ограничение модели': 'Контроль оптики выявил расхождение знака момента и направления ускорения. '
                             'Проверьте соглашения SOAP. Тепловой режим и взаимозатенение неизвестны.',
    }
    if search is not None:
        binding = plan['scenario']['provenance']['system_program']['binding_hash']
        if (search['provenance']['system_design']['binding_hash'] != binding
                or search['results']['objective_units'].get('wheel_peak') != '1'):
            raise PlannerError('SUNSHADE_SEARCH_MISMATCH', 'Нужен поиск L1 для рабочего мира по доле кинетического момента')
        report['Поиск L1'] = [{'Y, м': p['values']['right_y_m'], load: p['objectives']['wheel_peak']}
                         for p in search['results']['front']]
    json.dumps(report, allow_nan=False)
    return report


def optical_controls(calculate):
    """Независимый контроль нормального падения. Сравниваем нативные векторы без смены их знака."""
    import numpy as np
    from astropy.constants import au, c
    from astropy.coordinates import get_body_barycentric
    from astropy.time import Time
    from scipy.spatial.transform import Rotation
    from planner.presets.radiometer import configure_screen

    results={}
    for case, coefficient in [('absorber',1.),('mirror',2.),('symmetric_pair',0.),('back_face',0.)]:
        project = configure_screen(create_project(calculate), compact=True)
        payload = world_input(project, component='spacecraft').scenario.config['soap_payload']
        instant=Time(payload['simulation']['start_time'])
        body=payload['spacecraft']
        earth=get_body_barycentric('earth',instant,ephemeris='builtin')
        sun=get_body_barycentric('sun',instant,ephemeris='builtin')
        ray=(earth-sun).xyz.to_value('m')+np.array(body['state_vector'][:3])*1000.
        distance=np.linalg.norm(ray)
        k=Rotation.from_quat(body['quaternion'],scalar_first=True).inv().apply(ray/distance)
        surface={'position':[0.,2.,0.],'normal':(k if case=='back_face' else -k).tolist(),
                 'area':3.2,'reflectivity':float(case=='mirror'),'specularity':1.}
        # Грань в ЦМ задаёт ненулевую освещённую площадь и имеет нулевое плечо.
        faces=[dict(surface,position=[0.,0.,0.],normal=(-k).tolist(),reflectivity=0.),surface]
        if case=='symmetric_pair':
            faces.append(dict(surface,position=[0.,-2.,0.]))
        payload['geometry']={'polygons':{'count':len(faces),'parameters':faces},
                             'solar_panels':{'count':0,'parameters':[]}}
        payload['forces'].update(gravity_torque=False,gravity_force=False,outer_gravity=False)
        body['state_vector'][3:]=[0.,0.,0.]
        with MissionPlanner(project) as planner:
            intent = planner.prepare(world_input(project))
            twin=planner.simulate(planner.check(planner.schedule(intent)),seed=42)
            if not twin.success or any(twin.telemetry_units.get('torque_'+axis)!='N m' for axis in 'xyz'):
                raise PlannerError("SUNSHADE_TELEMETRY_INVALID", "Требуется исполнение с измеренными компонентами момента в N м")
            row=next(row for row in twin.telemetry if 'torque_x' in row)
            native=np.array([row['torque_'+axis] for axis in 'xyz'])
            endpoint=next(row for row in reversed(twin.telemetry) if row.get('table')=='ephemeris')
            if endpoint['time_s']!=twin.schedule.scenario.horizon_s or any(
                    twin.telemetry_units.get('vel_'+axis)!='km/s' for axis in 'xyz'):
                raise PlannerError("SUNSHADE_TELEMETRY_INVALID", "Нужна конечная скорость в km/s на конце контрольного интервала")
            # В этом контроле установлена одна пирамида одинаковых роторов. SOAP
            # прибавляет их массу к spacecraft.mass при чтении control_systems.
            wheels=payload['control_systems']['reaction_wheels']
            total_mass_kg=body['mass']+wheels['count']*wheels['parameters'][0]['mass']
            mean_force=total_mass_kg*1000.*np.array([endpoint['vel_'+a] for a in 'xyz'])/endpoint['time_s']
        # S=1361 W/m² на 1 а.е.; эталон — момент на тело в правой системе.
        pressure=1361./c.value*(au.value/distance)**2
        absorber=np.cross(surface['position'],k)*surface['area']*pressure
        expected=coefficient*absorber
        # Численный контроль короткого шага, геометрия эталона задана на эпоху.
        tolerance=1.e-5*np.linalg.norm(absorber)
        matches=np.linalg.norm(native-expected)<=tolerance
        opposite=coefficient!=0 and np.linalg.norm(native+expected)<=tolerance
        # Поглощающая площадка в ЦМ вносит ещё SA/c в силу. Для пары силовые вклады складываются.
        force=(1.+(2. if case=='symmetric_pair' else coefficient))*surface['area']*pressure*ray/distance
        angle=math.degrees(math.atan2(np.linalg.norm(np.cross(mean_force,force)),np.dot(mean_force,force)))
        results[case]={'time_s':row['time_s'],'pressure_pa':float(pressure),'soap_nm':native.tolist(),'expected_nm':expected.tolist(),
                       'torque_status':'MATCH' if matches else 'OPPOSITE_SIGN' if opposite else 'MISMATCH',
                       'force_interval_s':[0.,endpoint['time_s']],'total_mass_kg':total_mass_kg,
                       'mean_force_from_velocity_n':mean_force.tolist(),
                       'expected_force_icrf_n':force.tolist(),'force_norm_ratio':float(np.linalg.norm(mean_force)/np.linalg.norm(force)),
                       'force_angle_deg':angle if np.linalg.norm(mean_force)>0 else None}
    return results


def search_geometry(project, directory, populations):
    """Сравнить бюджеты NSGA при одних границах Y и одной программе телескопа."""
    trials = []
    for size in populations:
        candidate = MissionProject.from_dict(project.to_dict())
        with MissionPlanner(candidate, run_directory=directory / f'population-{size}') as planner:
            world = world_input(candidate)
            search = planner.run_task(world, task='optimize_experiment_system',
                                      parameters={'population': size, 'generations': 1})
            trials.append((size, search.to_dict()))

    def score(row):
        size, search = row
        peak = min((p['objectives']['wheel_peak'] for p in search['results']['front']), default=math.inf)
        return peak, size

    # Эталон один для всех запусков. При равном выигрыше достаточно меньшего бюджета.
    return min(trials, key=score)


def study(calculate, args):
    from planner.presets.radiometer import configure_screen

    trial = configure_screen(create_project(calculate), right_y_m=args.right_y_m,
                             compact=args.short, wheel_dumps=args.wheel_dumps)
    reference = reference_project(trial)
    size, search = None, None
    if args.search_dir:
        size, search = search_geometry(trial, args.search_dir, args.population)

    def observe(project, label):
        plan, execution, measurements, estimate = run_local_experiment(project, calculate, data_root=args.study_dir)
        folder = args.study_dir / project.name
        counts = analyze(plan, execution, folder, world=world_input(project).data)
        print(label, counts, folder)
        results = dict(plan=plan, execution=execution, measurements=measurements, estimate=estimate)
        saved = {key: obj.to_dict() for key, obj in results.items()}
        (folder / 'observation.json').write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
        return saved

    base = observe(reference, 'Опорный экран')
    report = compare(**observe(trial, 'Рабочий экран'),
                     **{'reference_' + key: value for key, value in base.items()}, search=search)
    if search is not None:
        report['Выбранный размер популяции'] = size
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--compare-saved', action='store_true', help='Сравнить два выбранных в APS задания')
    source.add_argument('--compare-files', nargs=2, type=Path, metavar=('TRIAL', 'REFERENCE'),
                        help='Два файла observation.json, сначала рабочий, затем опорный')
    source.add_argument('--check-optics', action='store_true', help='Сопоставить силы и моменты при нормальном падении')
    parser.add_argument('--right-y-m', type=float, help='Положение правой секции рабочего экрана по Y, м')
    parser.add_argument('--short', action='store_true', help='Одна экспозиция вместо ON/OFF')
    parser.add_argument('--wheel-dumps', action='store_true', help='Две разгрузки при полной программе')
    parser.add_argument('--search-dir', type=Path, help='Выполнить поиск L1 и сохранить его контрольные точки')
    parser.add_argument('--population', nargs='+', type=int, default=[4], help='Размеры популяции для поиска L1')
    parser.add_argument('--study-dir', type=Path, help='Сохранить таблицу и график двух исполнений')
    parser.add_argument('--output', type=Path, help='Сохранить отчёт в JSON')
    args = parser.parse_args()
    if args.compare_saved:
        # В задании анализа нужны лишь выбранные результаты. Код опыта заново не исполняется.
        from planner.client.script import output_path, read_result
        results = {prefix + key: read_result(prefix + key) for prefix in ('', 'reference_')
                   for key in ('plan', 'execution', 'measurements', 'estimate')}
        report = compare(**results)
        args.output = output_path('report')
    elif args.compare_files:
        trial, reference = (json.loads(path.read_bytes()) for path in args.compare_files)
        report = compare(**trial, **{'reference_' + key: value for key, value in reference.items()})
    else:
        calculate = load_experiment(__file__)
        args.study_dir = args.study_dir or Path(os.getenv('PLANNER_DATA_ROOT', 'study'))
        report = optical_controls(calculate) if args.check_optics else study(calculate, args)
    if args.study_dir and not args.check_optics:
        rows = [{'y_m': screen['Положение секции, м'][1],
                 'wheel_peak': screen['Пиковая доля кинетического момента маховиков']}
                for screen in (report['Опорный экран'], report['Рабочий экран'])]
        report['Статистика'] = summarize(rows, x='y_m', y='wheel_peak', directory=args.study_dir)
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    else:
        print(text)


def make_variant(**options):
    from planner.presets.radiometer import configure_screen
    return configure_screen(load_world_project(__file__), **options)


# Для внешнего поиска передайте параметры в remote.population и функцию в search.run.
search_parameters = {
    'variables': {'seed': 'measure/seed'},
    'metrics': {'chi_square': 'estimate/metrics/chi_square', 'dof': 'estimate/metrics/dof',
                'peak': 'execute/metrics/maximum_wheel_momentum_fraction'},
    'initial': [{'seed': 42}, {'seed': 43}],
    'generations': 2,
    'execution_kind': 'worker',
}


def propose_next(rows):
    # Для двух независимых χ² с ν степенями свободы дисперсия разности равна 4ν.
    # При большом разбросе добавим ещё две реализации шума к контрольной.
    residuals = [row['metrics']['chi_square'] for row in rows]
    dof = rows[0]['metrics']['dof']
    count = 3 if (max(residuals) - min(residuals)) ** 2 > 4 * dof else 1
    seed = max(row['values']['seed'] for row in rows)
    return [{'seed': seed + i + 1} for i in range(count)]


if __name__ == '__main__':
    main()
