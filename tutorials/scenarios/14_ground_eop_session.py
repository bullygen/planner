"""S03. Наземная РСДБ: три станции, четыре источника ICRF3 и оценка параметров вращения Земли.

Мир задаёт состав базы и окна наблюдений. GDS размещает сканы; модель антенн
проверяет наведение; ARIADNA даёт задержки и производные для оценки ПВЗ.
Координаты каталожные. Ошибки, механика приводов и prior в этом опыте учебные.
"""
import argparse
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
import json
import math
from pathlib import Path

from astropy.time import Time
from planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ObservationGoal, ScenarioSnapshot, TimeWindow
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument
from planner.plugins.experiment.composition import compose_experiment
from planner.plugins.science.astrometry.ariadna_cfx import eop_window

EPOCH = '2014-04-23T13:00:00Z'
ICRF_SOURCE = 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt'
ICRF_SHA256 = '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb'
# RA и Dec в радианах из строк снимка IERS. Это направления фазовых центров;
# поток, структура квазаров и чувствительность антенн из координат не выводятся.
DIRECTIONS = [
    ('ICRF J073918.0+013704','0736+017',2.0040767788116987,0.028238543724819244,1408),
    ('ICRF J083740.2+245423','0834+250',2.2587648073186926,0.4346990798070876,1620),
    ('ICRF J092833.4-040908','0926-039',2.4808014991597886,-0.07247405585949512,1792),
    ('ICRF J094635.0+101706','0943+105',2.559457713550112,0.1795077653986414,1849),
]
# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
STATIONS = [
    ('BADARY',[-838200.9324,3865751.5664,4987670.908],[-.02696,-.00142,-.0035],-.004,54466.,'AZEL'),
    ('KALYAZIN',[2731190.445,2126198.279,5339535.645],[0.,0.,0.],0.,51544.5,'AZEL'),
    ('HART15M',[5085490.8006,2668161.4281,-2768692.6691],[-.0011,.0193,.0163],1.495,55197.,'AZEL'),
]


def make_intent(ephemeris_path=None, eop_path=None, *, file_refs=None, seed=42, scan_count=8):
    """Подготовить физический вход без вычисления расписания или задержек."""
    if type(scan_count) is not int or scan_count < 1:
        raise ValueError('Число сканов должно быть положительным целым')
    if eop_path is None:
        import ariadna_data
        eop_path = ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
    # EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
    epoch = Time(EPOCH, scale='utc')
    day = math.floor(epoch.mjd)
    identity, _, rows = eop_window(eop_path,[day])
    daily = {int(row[3]):row for row in rows}
    fraction = epoch.mjd-day
    x,y,dut1 = [(1.-fraction)*float(daily[day][i])+fraction*float(daily[day+1][i]) for i in (4,5,6)]
    if file_refs is None:
        files = {'ephemeris_path':str(Path(ephemeris_path).resolve(strict=True)), 'eop_path':str(Path(eop_path).resolve(strict=True))}
    else:
        if ephemeris_path is not None or identity['sha256'] != file_refs['eop']['sha256']:
            raise ValueError('Для геометрии и задержек нужен один закреплённый набор научных файлов')
        files = {'file_refs':file_refs}

    sources = [{'source_id':key,'name':alias,'ra_rad':ra,'dec_rad':dec,'frame':'ICRF','enabled':True,
                'provenance':{'source_url':ICRF_SOURCE,'source_sha256':ICRF_SHA256,'line':line}}
               for key,alias,ra,dec,line in DIRECTIONS]
    stations, native = [], {}
    for sid,xyz,velocity,offset,mjd,mount in STATIONS:
        stations.append({'station_id':sid,'name':sid,'ecef_m':xyz,'available':True,
            'initial_state':{'az_deg':180.,'el_deg':45.}, 'az_limits_deg':[-180.,540.], 'el_limits_deg':[5.,90.],
            'min_elevation_deg':10., 'max_az_speed_deg_s':2. if sid=='HART15M' else 10.,
            'max_el_speed_deg_s':1. if sid=='HART15M' else 10.,
            'az_acceleration_deg_s2':5.,'el_acceleration_deg_s2':5.,'settle_s':2.,
            'clock_noise':{'random_walk_s2_per_s':1e-26,'integrated_walk_s2_per_s3':1e-33},
            'wet_turbulence':{'cn_m_minus_one_third':1e-7,'height_m':1000.,
                              'wind_enu_m_s':[5.,0.,0.],'quadrature_order':16}})
        native[sid] = {'name':sid,'velocity_m_per_year':velocity,'axis_offset_m':offset,
                       'coordinate_epoch_mjd':mjd,'mount':mount}
    prior_diagonal = [1e4]*3 + [100.]*4 + [1.]*3
    config = {'sample_axis_rates':True,'stations':stations,'sources':sources,'constraints':[],
        'eop':{'xp_rad':math.radians(x/3600.),'yp_rad':math.radians(y/3600.),'dut1_s':dut1},
        'minimum_stations_per_science_scan':3,'scan_duration_range_s':[20.,30.],'geometry_step_s':5.,
        'target_observations_per_day':1400,'observation_unit':'network_scan','data_latency':{'status':'not_modeled'},
        'gds':{'iterations':300,'restarts':2,'repair_steps':80,'seed':seed},
        'planning_metrics':{'action_kinds':['science_scan']},'objectives':[
            {'name':'scheduled_time','source':'planning','metric':'scheduled_time_s','direction':'max','unit':'s'}],
        'science':{'parameter_scales':[1e-8,1e-8,1e-4,1e-10,1e-10,1e-13,1e-13,.01,.01,.01],
            'true_parameter_offsets':[2e-9,-3e-9,5e-5,0.,0.,0.,0.,0.,0.,0.], 'delay_sigma_ps':20.,
            'prior_covariance_scaled':[[v if i==j else 0. for j in range(10)] for i,v in enumerate(prior_diagonal)],
            'delay_model':{'engine':'ariadna',**files,'stations':native,'block_s':30.,'degree':5,'sample_s':6.,
                           'derivative_steps':{'xp_rad':1e-7,'yp_rad':1e-7,'ut1_s':.1}}}}
    scene=ScenarioSnapshot(name='ground-network',scenario='antennaarray',frame='ICRF',epoch_utc=EPOCH,
        horizon_s=float(160*scan_count),time_quantum_s=5.,seed=seed,sandbox=True,config=config,
        profile=EngineProfile(name='network-eop',scheduler='gds',twin='antenna',observation='eop',science='fisher'))
    goals=Goals(name='geodetic-scans')
    for i in range(scan_count):
        start=50.+i*160
        goals.add(ObservationGoal(name=f'scan-{i+1}',target_id=sources[i%len(sources)]['source_id'],
                  kind='science_scan',duration_s=25.,resources=list(native),
                  parameters={'instrument_ids':['feed-'+sid for sid in native]},
                  windows=[TimeWindow(name='scan-window',start_s=start,end_s=start+45.)]))
    intent=ExperimentIntent(name='earth-rotation-session',scenario=scene,goals=goals,seed=seed)
    for sid in native:
        intent=attach_observing_instrument(intent,instrument_id='feed-'+sid,title='Приёмник '+sid,
            carrier_id=sid,position_m=[0.,0.,0.],quaternion_wxyz=[1.,0.,0.,0.],
            observation_contract={'available':True,'unavailable':[],'exclusive_resources':['front-end']})
    intent.provenance.update(catalogue_sha256=ICRF_SHA256, eop_sha256=identity['sha256'],
        observables='simulated network delays', drive_and_noise='synthetic', correlation_latency='unknown')
    return intent


def make_world(intent):
    """Связать три антенны, три отдельных приёмника и цели одной общей программы."""
    scene=intent.scenario
    components, mounts, bindings = [], [], []
    for st in scene.config['stations']:
        sid=st['station_id']
        feed='feed-'+sid
        components.extend([{'id':sid,'kind':'ground_antenna','roles':['carrier'],'title':sid},
                           {'id':feed,'kind':'receiver','roles':['instrument'],'title':'Приёмник '+sid}])
        mounts.append({'instrument_id':feed,'carrier_id':sid,'position_m':[0.,0.,0.],'quaternion_wxyz':[1.,0.,0.,0.]})
        bindings.extend([{'component_id':sid,'input_ref':intent.name,'object_id':'station:'+sid},
                         {'component_id':feed,'input_ref':intent.name,'object_id':'instrument:'+feed}])
    for row in scene.config['sources']:
        key=row['source_id']
        components.append({'id':key,'kind':'sky_source','roles':['target'],'title':row['name']})
        bindings.append({'component_id':key,'input_ref':intent.name,'object_id':'source:'+key})
    observations=[{'id':g.name,'target_id':g.target_id,'instrument_ids':g.parameters['instrument_ids'],
                   'window_s':[g.windows[0].start_s,g.windows[0].end_s],'duration_s':g.duration_s} for g in intent.goals.get_items()]
    return compose_experiment('network-world',system_id='Наземный интерферометр',epoch_utc=scene.epoch_utc,
        horizon_s=scene.horizon_s,components=components,mounts=mounts,model_bindings=bindings,observations=observations)


# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
INPUT_VERSIONS = {}


def make_project(*, intent=None, **options):
    from planner.domain import MissionProject
    if intent is None:
        intent = make_intent(**options)
    project = MissionProject(name="experiment")
    project.add_item(intent)
    project.add_item(make_world(intent))
    return apply_input_versions(project, INPUT_VERSIONS)


PROJECT_CODE = {'format_id':'aps-project-code-2.0','entrypoint':'main.py:main','sections':{
    'project':{'symbol':'main.py:make_project','projection':'snapshot','versions':'INPUT_VERSIONS'},
    'world':{'symbol':'main.py:make_world','projection':'snapshot'},
    'program':{'symbol':'main.py:run_experiment','projection':'regions','region':'observations',
               'planner_parameter':'planner','project_parameter':'project','graph_name':'network-delays',
               'inputs':{'world':{'entity':'network-world'}}}}}


def run_experiment(planner, project):
    """Один общий план; каждая базовая задержка формируется на исполненной паре."""
    world = project.get_item('network-world')
    # aps:region observations v2
    # aps:node bind
    bound = planner.run_task(world, task='bind_experiment_system')
    # aps:node program
    intent = planner.run_task(bound, task='compile_experiment_system')
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    delays = planner.synthesize(execution, seed=42)
    # aps:node estimate
    solution = planner.infer(delays)
    # aps:end observations
    return checked, execution, delays, solution


def main():
    from planner import MissionPlanner
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris',type=Path,required=True)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--scans',type=int,default=8)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--stages',action='store_true')
    args=parser.parse_args()
    intent=make_intent(args.ephemeris,args.eop,scan_count=args.scans)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(),ensure_ascii=False))
    if args.stages:
        project=make_project(intent=intent)
        with MissionPlanner(project) as planner:
            values=run_experiment(planner,project)
        args.output.with_suffix('.stages.json').write_text(json.dumps({key:obj.to_dict() for key,obj in zip(
            ('plan','execution','measurements','estimate'),values,strict=True)},ensure_ascii=False))


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        # Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
        options = json.loads(context["argv"][1]) if len(context["argv"]) == 2 else {}
        if context.get("input_refs"):
            options["file_refs"] = context["input_refs"]
            options["eop_path"] = Path(context["inputs"]["eop"])
        project = make_project(**options)
        bindings = {alias: row["entity"] for alias, row in PROJECT_CODE["sections"]["program"]["inputs"].items()}
        write_prepared_inputs(project, context, bindings)
    else:
        main()
