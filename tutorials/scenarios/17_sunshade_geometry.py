"""S08. Сравнение геометрий двухсекционного солнечного экрана при фиксированной программе.

Параметр в метрах меняет положение правой отражающей секции. Отдельные
входы SOAP задают сопоставимые исполнения. Замеры относятся к учебной
геометрии; механическая квалификация и тепловой режим экрана неизвестны.
"""

# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
# Начало задано по UTC. Интервал расчёта, шаг интегрирования и период
# записи телеметрии указаны в секундах. Сетку планирования задаёт L2.
# Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
# Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
# Программа наблюдений ниже может явно заменить его наведением на цель.
# angular_velocity. rad/s в осях корпуса.
# inertia_tensor. Главные моменты, kg*m^2.
# mass. Масса аппарата в сборе, кг.
# Плоские поверхности в осях корпуса: центры в m относительно центра
# масс, единичные нормали, площади в m^2. Оптические коэффициенты
# reflectivity/specularity безразмерны и не являются КПД батареи.
# Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
# Это геометрия для сил/моментов излучения. Электрический баланс
# определяется отдельными, явно заданными параметрами resources.
# Одна запись parameters описывает пирамиду из четырёх маховиков.
# Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
# initial_speed. Четыре скорости, rad/s.
# speed_limit. rad/s; предел момента H=Izz*speed_limit.
# dump_speed. dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
# Ноль не означает выключение привода; задавайте параметры явно.
# control_order. Маховики; второй орган выключен.
# Команды stop/scan/slew/dump задаются программой опыта отдельно.
# Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
# секунды координации, эфемериды, гравитационные константы и магнитное поле.
# Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
# RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
# cryogenic_receiver_groups. Явная зависимость этих каналов от охлаждения.
from planner.errors import PlannerError
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from planner.program_source import object_name, project_program, surface_coordinate
from planner import MissionPlanner
from planner.client.project_inputs import apply_input_versions, generator_origin, run_program
from planner.domain import MissionProject
from astropy import units as u
from planner import World
from planner.presets.radiometer import Radiometer, add_wheel_unloads, set_reference_pointing, start_at_reference

def make_configuration(target_id, *, band="GP3", reference_target=None, spectrum=False):
    """Синтетическая чувствительность, постоянный поток и отклик каналов."""
    # Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
    title, sefd_jy = "Спектральный радиометр GP3", 1000.
    receiver = Radiometer(title, sefd=sefd_jy * u.Jy, band=band)
    return receiver.measurement(target_id, reference_target=reference_target, spectrum=spectrum)


def make_intent(*, seed=42, on_off=True, spectrum=True, wheel_dumps=True):
    """Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.

    seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
    последующем вызове планирования или моделирования, а не этой фабрикой.
    """
    intent = build_spacecraft_input(seed=seed, exposure_s=4.0, scan_count=3 if on_off else 1)
    scene = intent.scenario
    goals = list(intent.goals.get_items())
    receiver = Radiometer("Спектральный радиометр GP3", sefd=1000 * u.Jy)
    if on_off:
        on_a, on_b, off = goals
        # Оба источника имеют заданные синтетические потоки. Разные направления
        # требуют проверки фактического манёвра SOAP между экспозициями.
        reference = set_reference_pointing(scene, off)
    else:
        reference = None
    instrument = receiver.measurement(goals[0].target_id, reference_target=reference, spectrum=spectrum)
    if on_off:
        receiver.spectrum(instrument, on=[on_a, on_b], reference=off)
    # Источник определяет направление. Смонтированный прибор задаёт единую
    # схему записи и допуск наведения для всех экспозиций программы мира.
    intent = receiver.mount(intent, measurement=instrument, position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.])
    if on_off:
        # Начальное состояние и связь с общим OFF задаются до расчёта.
        # Поворот от OFF к ON рассчитывает SOAP из фактического состояния.
        start_at_reference(intent, off, before=[] if wheel_dumps else [on_a, on_b])
    if wheel_dumps:
        # Следующие условия относятся к программе ON/OFF при включённых разгрузках.
        # После первой разгрузки давление света и гравитационный момент
        # продолжают менять момент маховиков между наблюдениями.
        # Начальное состояние из soap_configuration — покой. Измеряем накопление
        # при разгоне, торможении и удержании под внешними моментами в самом опыте.
        # Снять общий OFF первым, затем один раз навестись на источник.
        # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
        # Очерёдность нужна для измерения влияния разгрузки между двумя ON.
        # Смежность уже задана dump_and_stabilize.
        add_wheel_unloads(intent)
    return intent


def make_world(intent, name):
    """Носитель, радиометр и два направления той же наблюдательной программы."""
    world = World(name, title="Телескоп с двухсекционным экраном", model=intent)
    telescope = world.spacecraft()
    receiver = world.mount("radiometer", on=telescope)
    sources = {s["source_id"]: world.source(s["source_id"]) for s in intent.scenario.config["sources"]}
    for goal in intent.goals.get_items():
        if goal.kind == "point":
            world.observe(sources[goal.target_id], with_instrument=receiver, exposure=goal.duration_s, name=goal.name)
    return world.build()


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


def screen_position():
    # aps:parameter right_y_m
    center_y_m = 4.0  # Координата центра правой секции в связанной системе корпуса.
    return center_y_m


def trial_geometry(polygons, right_y_m):
    """Построить исследуемую форму. Здесь можно изменить секции независимо от опорного экрана."""
    return screen_geometry(polygons, right_y_m)


def trial_names():
    # aps:parameter telescope_version
    telescope = "telescope-trial"
    # aps:parameter world_version
    world = "screen-trial"
    return telescope, world


def make_project(*, right_y_m=None, compact=False, wheel_dumps=False):
    """Создать независимые входы с одинаковыми начальными условиями и командами."""
    if compact and wheel_dumps:
        raise PlannerError("SUNSHADE_DUMPS_UNAVAILABLE", "Для разгрузок требуется полная программа ON/OFF")
    if right_y_m is None:
        right_y_m = screen_position()
    template = make_intent(on_off=not compact, spectrum=not compact, wheel_dumps=wheel_dumps)
    project = MissionProject(name="sunshade-study")
    trial_input,trial_world = trial_names()
    for name, world_name, offset in [('telescope-reference','screen-reference',2.),(trial_input,trial_world,right_y_m)]:
        instrument = template.clone()
        instrument.name = name
        cfg = instrument.scenario.config
        geometry = cfg['soap_payload']['geometry']
        generator = screen_geometry if name == 'telescope-reference' else trial_geometry
        geometry['polygons'] = generator(geometry['polygons'],offset)
        cfg['description'] = ("Секции оптически активны, масса и инерция рамы фиксированы. "
            "Тепловая квалификация и взаимозатенение неизвестны. "
            "Контроль --check-optics выявил расхождение знака момента и направления ускорения. "
            "Соглашения SOAP требуют независимой проверки.")
        instrument.provenance.update(purpose="sunshade_geometry", screen={
            **generator_origin(generator, base=screen_geometry),
            'width_m':1.6,'height_m':2.,'right_polygon_index':1,
            'mass_model':'Оптически активные секции считаются безмассовыми на фиксированной раме; масса, ЦМ и инерция корпуса заданы.',
            'shadow_model':'Для разнесённых секций принята свободная освещённая сторона. Затенение другими конструкциями не проверено.',
            'thermal_qualification':'UNKNOWN'})
        cfg['objectives'] = [{'name':'wheel_peak','source':'execution','metric':'maximum_wheel_momentum_fraction',
                              'direction':'min','unit':'1'}]
        world = make_world(instrument,world_name)
        # L1 двигает тот же центр в пределах допустимого семейства. Все прочие
        # поля, цели и окна берутся из закреплённого исходного мира.
        if name==trial_input:
            world.data['optimization'] = {'mode':'pareto','engine':'nsga','repair_limit':0,
                'parameters':{'population':4,'generations':1},'variables':[{
                    'name':'right_y_m','bounds':[2.,4.],'step':2.,'targets':[{'input_ref':instrument.name,
                    'path':['scenario','config','soap_payload','geometry','polygons','parameters',1,'position',1]}]}]}
        project.add_item(instrument)
        project.add_item(world)
    return apply_input_versions(project, INPUT_VERSIONS)


INPUT_VERSIONS = {}

PROJECT_CODE = project_program(
    'sunshade-study',
    inputs={'world': 'screen-trial', 'reference': 'screen-reference'},
    analysis='compare',
    region='screen',
    generator='screen',
    parameters={
        'right_y_m': surface_coordinate(
            'screen_position', model='telescope', polygon=1, axis='y', title='Координата Y правой секции',
        ),
        'telescope_version': object_name('trial_names', 'telescope', title='Название аппарата'),
        'world_version': object_name('trial_names', 'world', title='Название мира'),
    },
)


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
    search = planner.run_task(world, task="optimize_experiment_system")
    # aps:end screen
    return checked,execution,measurements,estimate,ref_plan,ref_execution,ref_measurements,ref_estimate,search


def compare(plan, execution, measurements, estimate, reference_plan, reference_execution,
            reference_measurements, reference_estimate, search):
    """Сравнить два исполнения одной программы. Разность равна рабочему значению минус опорное."""
    import json
    from planner.errors import PlannerError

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
    binding = plan['scenario']['provenance']['system_program']['binding_hash']
    if (search['provenance']['system_design']['binding_hash'] != binding
            or search['results']['objective_units'].get('wheel_peak') != '1'):
        raise PlannerError('SUNSHADE_SEARCH_MISMATCH', 'Нужен поиск L1 для рабочего мира по доле кинетического момента')
    report = {
        'Команд': len(plan['actions']),
        'Опорный экран': reference,
        'Рабочий экран': trial,
        'Изменение пиковой доли': trial[load] - reference[load],
        'Поиск L1': [{'Y, м': p['values']['right_y_m'], load: p['objectives']['wheel_peak']}
                     for p in search['results']['front']],
        'Ограничение модели': 'Контроль оптики выявил расхождение знака момента и направления ускорения. '
                             'Проверьте соглашения SOAP. Тепловой режим и взаимозатенение неизвестны.',
    }
    json.dumps(report, allow_nan=False)
    return report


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


def prepared_bindings(project):
    telescope, world = trial_names()
    return {"world": world, "reference": "screen-reference", "telescope": telescope,
            "reference_telescope": "telescope-reference"}, None


if __name__ == "__main__":
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE, prepared=prepared_bindings)
