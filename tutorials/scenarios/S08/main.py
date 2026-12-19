"""S08. Сравнение геометрий двухсекционного солнечного экрана при фиксированной программе.

Параметр в метрах меняет положение правой отражающей секции. Отдельные
входы SOAP задают сопоставимые исполнения. Замеры относятся к учебной
геометрии; механическая квалификация и тепловой режим экрана неизвестны.
"""

import argparse
import json
import math
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from planner import MissionPlanner
from planner.domain import Goals
from planner.errors import PlannerError
from planner.presets.radiometer import add_wheel_unloads
from planner.presets.spacecraft import soap_configuration
from planner.world_source import load_world_project, run_world_program

variants = run_path(str(Path(__file__).with_name("variants.py")))
make_intent = variants["make_intent"]
make_world = variants["make_world"]
make_configuration = variants["make_configuration"]
trial_names = variants["trial_names"]
prepared_bindings = variants["prepared_bindings"]
compare = run_path(str(Path(__file__).with_name('compare.py')))['compare']


def screen_geometry(polygons, right_y_m):
    """Заменить заднюю отражающую грань двумя прямоугольниками в плоскости YZ.

    Ширина каждой секции по Y равна 1,6 м, высота по Z — 2 м. Их внутренние
    края оставляют свободную центральную полосу шириной 2 м. Габарит рамы
    по Y равен ±5 м. Расположение остальных поверхностей и панелей задано выше.
    """
    from copy import deepcopy
    width, height = 1.6, 2.
    if type(right_y_m) not in (int, float) or not math.isfinite(right_y_m):
        raise PlannerError("SUNSHADE_POSITION_INVALID", "Координата правой секции должна быть конечной, в метрах")
    if right_y_m-width/2 < 1. or right_y_m+width/2 > 5.:
        raise PlannerError("SUNSHADE_POSITION_INVALID", "Секция пересекает центральную полосу или выходит за раму")
    original, *other = polygons['parameters']
    if original['normal'] != [-1.,0.,0.] or not math.isclose(original['area'],2*width*height):
        raise PlannerError("SUNSHADE_FACE_INVALID", "Для этой постановки нужна задняя грань площадью 6,4 м² с нормалью −X")
    sections = []
    for y in (-2., right_y_m):
        section = deepcopy(original)
        section.update(area=width * height, position=[original['position'][0], y, 0.])
        sections.append(section)
    surfaces = sections + deepcopy(other)
    return {'count': len(surfaces), 'parameters': surfaces}


def trial_geometry(polygons, right_y_m):
    """Построить исследуемую форму. Здесь можно изменить секции независимо от опорного экрана."""
    return screen_geometry(polygons, right_y_m)


def screen_position():
    trial = make_project().get_item('telescope-trial')
    return trial.scenario.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'reference_world.py', 'world.py')


def short_program(instrument, world):
    """Одна экспозиция на научном источнике с постоянным потоком, без опорного направления."""
    scene = instrument.scenario
    config = scene.config
    first = next(iter(instrument.goals.get_items()))
    instrument.goals = Goals(name=instrument.goals.name)
    instrument.goals.add(first)
    scene.horizon_s = 8.
    config['soap_payload']['simulation']['interval'] = scene.horizon_s
    config['resources']['base_power_w'][0]['end_s'] = scene.horizon_s
    config['soap_payload']['spacecraft']['quaternion'] = first.parameters['target_quaternion_wxyz']
    config['transition'].pop('idle_hold_parameters', None)
    config['sources'] = [source for source in config['sources'] if source['source_id'] == first.target_id]
    config['science']['radiometer'] = make_configuration(first.target_id)
    instrument.provenance['instrument_inputs'] = 'explicit synthetic constant flux, sensitivity, bandwidth and independence'
    world['observations'] = [row for row in world['observations'] if row['id'] == first.name]
    world['components'] = [row for row in world['components'] if row['id'] != 'reference-direction']
    world['model_bindings'] = [row for row in world['model_bindings'] if row['component_id'] != 'reference-direction']


def make_variant(*, right_y_m=None, compact=False, wheel_dumps=False):
    """Менять только заказанные параметры обеих программ и рабочей секции."""
    if compact and wheel_dumps:
        raise PlannerError("SUNSHADE_DUMPS_UNAVAILABLE", "Для разгрузок требуется полная программа ON/OFF")
    project = make_project()
    if right_y_m is not None:
        trial = project.get_item('telescope-trial')
        width = trial.provenance['screen']['width_m']
        if type(right_y_m) not in (int, float) or not math.isfinite(right_y_m):
            raise PlannerError("SUNSHADE_POSITION_INVALID", "Координата правой секции должна быть конечной, в метрах")
        if right_y_m - width / 2 < 1. or right_y_m + width / 2 > 5.:
            raise PlannerError("SUNSHADE_POSITION_INVALID", "Секция пересекает центральную полосу или выходит за раму")
        geometry = trial.scenario.config['soap_payload']['geometry']
        geometry['polygons']['parameters'][1]['position'][1] = right_y_m
    if compact or wheel_dumps:
        for label in ('reference', 'trial'):
            instrument = project.get_item('telescope-' + label)
            world = project.get_item('screen-' + label).data
            config = instrument.scenario.config
            config['constraints'] = [row for row in config['constraints']
                                     if row['name'] not in ('reference-before-point-0', 'reference-before-point-1')]
            if compact:
                short_program(instrument, world)
            else:
                add_wheel_unloads(instrument)
            world['horizon_s'] = instrument.scenario.horizon_s
    return project


def run_experiment(planner, project):
    """Два физических исполнения и штатный поиск L1 на том же семействе экранов."""
    world = project.get_item("screen-trial")
    reference = project.get_item("screen-reference")
    # aps:region screen v2
    # aps:node program
    program = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(program)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements = planner.synthesize(execution, seed=42)
    # aps:node estimate
    estimate = planner.infer(measurements)
    # aps:node program_reference
    ref_program = planner.prepare(reference)
    # aps:node schedule_reference
    ref_schedule = planner.schedule(ref_program)
    # aps:node check_reference
    ref_plan = planner.check(ref_schedule)
    # aps:node execute_reference
    ref_execution = planner.simulate(ref_plan, seed=42)
    # aps:node measure_reference
    ref_measurements = planner.synthesize(ref_execution, seed=42)
    # aps:node estimate_reference
    ref_estimate = planner.infer(ref_measurements)
    # aps:node search
    search = planner.run_task(world, task="optimize_experiment_system",
                              parameters={'population': 4, 'generations': 1})
    # aps:end screen
    return checked,execution,measurements,estimate,ref_plan,ref_execution,ref_measurements,ref_estimate,search

L1_SEARCH = {'variables': {'size': 'search/parameters/population'},
 'metrics': {'peak': 'search/results/front/0/objectives/wheel_peak',
             'reference': 'execute_reference/metrics/maximum_wheel_momentum_fraction'},
 'initial': [{'size': 4}, {'size': 8}],
 'generations': 2,
 'execution_kind': 'worker'}


def next_population(rows):
    # При равном выигрыше относительно опорного экрана предпочитаем меньший бюджет.
    best = min(rows, key=lambda row: (row['metrics']['peak'] - row['metrics']['reference'],
                                      row['values']['size']))
    return [{'size': best['values']['size'] + 2}]


def optical_controls():
    """Независимый контроль нормального падения. Сравниваем нативные векторы без смены их знака."""
    import numpy as np
    from astropy.constants import au, c
    from astropy.coordinates import get_body_barycentric
    from astropy.time import Time
    from scipy.spatial.transform import Rotation

    results={}
    for case, coefficient in [('absorber',1.),('mirror',2.),('symmetric_pair',0.),('back_face',0.)]:
        project=make_project(compact=True)
        trial_input,trial_world=trial_names()
        payload=project.get_item(trial_input).scenario.config['soap_payload']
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
            program = planner.prepare(project.get_item(trial_world))
            twin=planner.simulate(planner.check(planner.schedule(program)),seed=42)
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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--right-y-m',type=float,help='Координата центра правой секции по Y, м')
    parser.add_argument('--short',action='store_true',help='Одна закреплённая экспозиция')
    parser.add_argument('--check-optics',action='store_true',help='Сравнить знак и модуль момента на контрольных поверхностях')
    parser.add_argument('--wheel-dumps',action='store_true',help='Расширенная программа с двумя разгрузками')
    parser.add_argument('--output',type=Path,help='Сохранить именованные результаты для сравнения')
    parser.add_argument('--search-dir',type=Path,help='Сохранить варианты и checkpoint L1')
    args=parser.parse_args()
    if args.check_optics:
        print(json.dumps(optical_controls(),ensure_ascii=False,indent=2))
        return
    project=make_project(right_y_m=args.right_y_m,compact=args.short,wheel_dumps=args.wheel_dumps)
    with TemporaryDirectory(prefix='aps-screen-') as temporary, MissionPlanner(
            project,run_directory=args.search_dir or Path(temporary)) as planner:
        keys=('plan','execution','measurements','estimate','reference_plan','reference_execution',
              'reference_measurements','reference_estimate','search')
        results = {k:v.to_dict() for k,v in zip(keys,run_experiment(planner,project),strict=True)}
        report = compare(**results)
        for screen in ('Опорный экран', 'Рабочий экран'):
            print(report[screen]['Положение секции, м'], report[screen]['Пиковая доля кинетического момента маховиков'])
        print('L1',[(p['values'],p['objectives']) for p in results['search']['results']['front']])
        if args.output:
            args.output.write_text(json.dumps(results,ensure_ascii=False))


if __name__ == "__main__":
    run_world_program(main, make_project, __file__)
