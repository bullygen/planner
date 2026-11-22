"""S06. Графовый Transformer, GDS и физическая проверка сеансов наземной РСДБ.

Веса обучаются на месте. До обучения фиксируются семейства задач, контрольные
выборки и критерии сравнения. Малый CPU-опыт проверяет путь данных до L4.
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


def make_intent(ephemeris_path=None, eop_path=None, *, file_refs=None, seed=42, scan_count=4, source_order=(0,1,2,3), cadence_s=160., settle_s=2.):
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
            'az_acceleration_deg_s2':5.,'el_acceleration_deg_s2':5.,'settle_s':settle_s,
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
            {'name':'ut1_uncertainty','source':'science','metric':'sigma_ut1_s','direction':'min','unit':'s'}],
        'science':{'parameter_scales':[1e-8,1e-8,1e-4,1e-10,1e-10,1e-13,1e-13,.01,.01,.01],
            'true_parameter_offsets':[2e-9,-3e-9,5e-5,0.,0.,0.,0.,0.,0.,0.], 'delay_sigma_ps':20.,
            'prior_covariance_scaled':[[v if i==j else 0. for j in range(10)] for i,v in enumerate(prior_diagonal)],
            'delay_model':{'engine':'ariadna',**files,'stations':native,'block_s':30.,'degree':5,'sample_s':6.,
                           'derivative_steps':{'xp_rad':1e-7,'yp_rad':1e-7,'ut1_s':.1}}}}
    scene=ScenarioSnapshot(name='ground-network',scenario='antennaarray',frame='ICRF',epoch_utc=EPOCH,
        horizon_s=float(cadence_s*scan_count),time_quantum_s=5.,seed=seed,sandbox=True,config=config,
        profile=EngineProfile(name='network-eop',scheduler='gds',twin='antenna',observation='eop',science='fisher'))
    goals=Goals(name='geodetic-scans')
    for i in range(scan_count):
        start=50.+i*cadence_s
        goals.add(ObservationGoal(name=f'scan-{i+1}',target_id=sources[source_order[i%len(source_order)]]['source_id'],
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


INPUT_VERSIONS = {}


def make_project(ephemeris_path=None, eop_path=None, *, file_refs=None, scans=4):
    """Разделить типы сеансов до рестартов. Повтор учителя не создаёт нового семейства."""
    from planner.domain import ScenarioGeneratorConfig
    if not 4 <= scans <= 12:
        raise ValueError('Для программы требуется от 4 до 12 сканов')
    def session(order, cadence, settle, count):
        return make_intent(ephemeris_path,eop_path,file_refs=file_refs,source_order=order,
                           cadence_s=cadence,settle_s=settle,scan_count=count)
    # Кортеж задаёт порядок четырёх квазаров, период между окнами (с), успокоение
    # привода (с) и длину программы. OOD — более длинный сеанс с медленным приводом.
    cases=[
        ('sweep-east','train',(0,1,2,3),140.,1.,scans),
        ('paired-arcs','train',(0,2,1,3),180.,3.,scans+1),
        ('reverse-calibration','validation',(3,2,1,0),150.,1.5,scans),
        ('return-scan','validation',(1,0,3,2),170.,2.5,scans+1),
        ('west-loop','test',(3,0,1,2),155.,1.8,scans),
        ('interleaved','test',(0,3,1,2),165.,2.2,scans),
        ('long-slow-drive','ood_test',(1,3,0,2),210.,8.,scans+4),
        ('long-repeat-session','ood_test',(0,1,2,3),160.,2.,scans+4),
    ]
    families=[]
    for index,(name,split,order,cadence,settle,count) in enumerate(cases):
        intent=session(order,cadence,settle,count)
        families.append({'family_id':name,'split':split,'instances':1,'seed':81+index,'intent':intent.to_dict()})
    source=ScenarioGeneratorConfig(name='session-families',config={'generation':{'max_instances':len(cases),'families':families}},
        provenance={'purpose':'technical_cpu_study','selection':'physical session families before teacher restarts'})
    # Мир конструктора — ещё один самостоятельный сеанс для проверки предложения
    # и заказа графиков. Он не участвует в настройке весов или в выборе порога.
    showcase=session((0,1,3,2),160.,2.,scans)
    project=MissionProject(name='graph-schedule')
    project.add_item(showcase)
    project.add_item(make_world(showcase))
    project.add_item(source)
    return apply_input_versions(project,INPUT_VERSIONS)


PROJECT_CODE = {
    'format_id':'aps-project-code-2.0','entrypoint':'main.py:main',
    'sections':{'project':{'symbol':'main.py:make_project','projection':'snapshot','versions':'INPUT_VERSIONS'},
        'world':{'symbol':'main.py:make_world','projection':'snapshot'},
        'program':{'symbol':'main.py:run_experiment','projection':'regions','region':'learning',
            'planner_parameter':'planner','project_parameter':'project','graph_name':'learned-vlbi-schedule',
            'inputs':{'world':{'entity':'network-world'},'families':{'entity':'session-families'}}}}}


def run_experiment(planner,project):
    """Разметить планы двойником, обучить сеть, сравнить её с GDS и исполнить контрольный сеанс."""
    world=project.get_item('network-world')
    families=project.get_item('session-families')
    # aps:region learning v2
    # aps:node bind
    bound=planner.run_task(world,task='bind_experiment_system')
    # aps:node program
    intent=planner.run_task(bound,task='compile_experiment_system')
    # aps:node instances
    instances=planner.generate_training_instances(families)
    # aps:node teacher
    teacher=planner.solve_teacher(instances,restarts=2,physical_checks=False)
    # aps:node alternate
    alternatives=planner.perturb_plans(teacher,per_plan=1,seed=42,move_slots=2)
    # aps:node selection
    selected=planner.select_simulation_batch(alternatives,max_rollouts=24,per_instance=3)
    # aps:node rollouts
    simulated=planner.simulate_training(selected,workers=1,diagnostic_every=0)
    # aps:node labels
    labels=planner.run_science_generator(simulated,enabled=True,workers=1)
    # aps:node dataset
    dataset=planner.build_dataset(labels,max_pairs_per_instance=12)
    # aps:node train
    trained=planner.train(dataset,configuration={
        'seed':42,'device':'cpu','cpu_threads':1,'deterministic':True,'batch_size':1,
        'stages':[{'name':'gds_imitation_pretrain','epochs':1},{'name':'simulator_value_training','epochs':1}],
        'architecture':{'hidden_size':64,'layers':2,'attention_heads':4,'feedforward_size':128,'dropout':0.},
        'max_parameters':500000,'max_training_steps':48,'max_validation_steps':32,'shuffle_buffer':8,
        'learning_rate':0.001,'weight_decay':0.01,'gradient_clip_norm':1.,
        'optimizer':{'name':'adamw','betas':[0.9,0.999],'eps':1e-8,'amsgrad':False,'foreach':False},
        'loss_weights':{'policy':1.,'outcome':{},'ranking':{}}})
    # aps:node compare
    comparison=planner.benchmark(trained,dataset=dataset,configuration={
        'role':'l2','confidence':0.95,'minimum_test_families':2,'max_instances':4,
        'split_limits':{'test':2,'ood_test':2},'minimum_structural_feasible_fraction':1.,
        'maximum_failure_increase':0.05,'minimum_cost_reduction':0.05,'minimum_ranking_gain':0.05,
        'objective_absolute_tolerance':{'ut1_uncertainty':0.},'max_ranking_pairs':12,
        'ranking_preference':{'objective:ut1_uncertainty':1.},
        'inference':{'mode':'neural_proposal_gds_repair','beam_width':1,'top_k':1,
                     'max_steps':16,'max_expansions':32,'max_repairs':1,'ood_range_tolerance':0.}})
    # aps:node proposal
    proposal=planner.propose(intent,training_run=trained,configuration={
        'mode':'neural_proposal_gds_repair','beam_width':1,'top_k':1,'max_steps':16,
        'max_expansions':32,'max_repairs':1,'ood_range_tolerance':0.})
    # aps:node check
    checked=planner.check(proposal)
    # aps:node execute
    execution=planner.simulate(checked, seed=42)
    # aps:node measure
    delays=planner.synthesize(execution,seed=42)
    # aps:node estimate
    estimate=planner.infer(delays)
    # aps:end learning
    return checked,execution,delays,estimate,dataset,trained,comparison,proposal


def main():
    from planner import MissionPlanner
    from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
    from planner.storage.local_project_store import ProjectStore
    import ariadna_data
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    parser.add_argument('--project',default='graph-schedule',help='Проект для входов, весов, сравнений и расписаний')
    parser.add_argument('--ephemeris',type=Path,help='JPL для нового проекта; в существующем проекте используются закреплённые файлы')
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--scans',type=int)
    parser.add_argument('--output',type=Path,help='Сохранить результаты этапов для сравнения')
    args=parser.parse_args()
    store=ProjectStore(args.data_root)
    name=args.project
    if args.ephemeris is None:
        if not store.project_path(name).is_dir() or args.scans is not None or args.eop is not None:
            parser.error('Укажите --ephemeris для новой постановки или --project с уже сохранёнными входами')
        project=store.open(name)
        inputs=MissionProject(name='graph-schedule')
        names={v['entity'] for v in PROJECT_CODE['sections']['program']['inputs'].values()}
        world=project.get_item(PROJECT_CODE['sections']['program']['inputs']['world']['entity'])
        if world is None:
            parser.error('В выбранном проекте нет мира этой программы')
        names.update(b['input_ref'] for b in world.data['model_bindings'])
        for item_name in sorted(names):
            item=project.get_item(item_name)
            if item is None:
                parser.error(f'В выбранном проекте отсутствует вход {item_name}')
            inputs.add_item(item.clone())
    else:
        project=store.open(name) if store.project_path(name).exists() else store.create(name)
        eop=args.eop or ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
        paths={'ephemeris':args.ephemeris,'eop':eop,**{key:eop.parent/key for key in CATALOGUES}}
        refs={key:store.put_artifact_file(name,path,role='project-input',
              media_type='application/octet-stream' if key=='ephemeris' else 'text/plain').to_dict() for key,path in paths.items()}
        inputs=make_project(eop_path=eop,file_refs=refs,scans=4 if args.scans is None else args.scans)
        for item in inputs.get_items():
            if item.name=='metadata':
                continue
            existing=project.get_item(item.name)
            if existing is None:
                project.add_item(item)
            elif existing.fingerprint()!=item.fingerprint():
                raise ValueError(f'В проекте уже другая версия {item.name}. Выберите новое имя --project.')
    from planner.storage.local_project_store import digest
    directory=store.project_path(name)/'runs'/digest(inputs.to_dict())[:24]
    directory.mkdir(parents=True,exist_ok=True)
    with MissionPlanner(project,artifact_store=store,run_directory=directory) as planner:
        values=run_experiment(planner,project)
        results={key:planner.materialize(obj) for key,obj in zip(
            ('plan','execution','measurements','estimate','dataset','training','benchmark','proposal'),values,strict=True)}
    store.save(name,project)
    print('Веса',results['benchmark'].model_hash,'допуск',results['benchmark'].metrics['passed'])
    for case in results['benchmark'].records:
        learned=case['learned']
        print(case['split'],case['family_id'],learned.get('simulation_success'),learned.get('objectives'),
              (learned.get('search') or {}).get('fallback'),learned.get('error'))
    if args.output:
        args.output.write_text(json.dumps({k:v.to_dict() for k,v in results.items()},ensure_ascii=False))


if __name__=='__main__':
    if (context:=preparation_context()) is not None:
        options=json.loads(context['argv'][1]) if len(context['argv'])==2 else {}
        if context.get('input_refs'):
            options['file_refs']=context['input_refs']
            options['eop_path']=Path(context['inputs']['eop'])
        project=make_project(**options)
        write_prepared_inputs(project,context,{alias:r['entity'] for alias,r in PROJECT_CODE['sections']['program']['inputs'].items()})
    else:
        main()
