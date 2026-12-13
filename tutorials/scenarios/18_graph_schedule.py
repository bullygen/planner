"""S06. Графовый Transformer, GDS и физическая проверка сеансов наземной РСДБ.

Веса обучаются на месте. До обучения фиксируются семейства задач, контрольные
выборки и критерии сравнения. Малый CPU-опыт проверяет путь данных до L4.
"""

from planner.errors import PlannerError
from planner import World
# RA и Dec в радианах из строк снимка IERS. Это направления фазовых центров;
# поток, структура квазаров и чувствительность антенн из координат не выводятся.
# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
from planner.presets.geodesy import DIRECTIONS, STATIONS, geodetic_network
import argparse
from planner.program_source import project_program
from planner.client.project_inputs import add_project_inputs, apply_input_versions, program_inputs, run_program
import json
from pathlib import Path

from planner.domain import ExperimentIntent, Goals, MissionProject, ObservationGoal
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument

EPOCH = '2014-04-23T13:00:00Z'
def make_intent(ephemeris_path=None, eop_path=None, *, file_refs=None, seed=42, scan_count=4, source_order=(0,1,2,3), cadence_s=160., settle_s=2.):
    """Подготовить физический вход без вычисления расписания или задержек."""
    # EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
    if type(scan_count) is not int or scan_count < 1:
        raise PlannerError('EXAMPLE_SCAN_COUNT', 'Число сканов должно быть положительным целым')
    # Координаты трёх станций и четырёх источников каталожные. Часы и механика приводов учебные.
    objective = {'name':'ut1_uncertainty','source':'science','metric':'sigma_ut1_s','direction':'min','unit':'s'}
    scene, provenance = geodetic_network(STATIONS, DIRECTIONS, epoch=EPOCH,
        horizon_s=cadence_s * scan_count, settle_s=settle_s, objective=objective,
        ephemeris_path=ephemeris_path, eop_path=eop_path, file_refs=file_refs, seed=seed)
    sources = scene.config['sources']
    station_names = [station['station_id'] for station in scene.config['stations']]
    goals=Goals(name='geodetic-scans')
    for i in range(scan_count):
        goals.add(ObservationGoal(name=f'scan-{i+1}',target_id=sources[source_order[i%len(source_order)]]['source_id'],
                  kind='science_scan',duration_s=25.,resources=station_names,
                  parameters={'instrument_ids':['feed-'+sid for sid in station_names]}))
    intent=ExperimentIntent(name='earth-rotation-session',scenario=scene,goals=goals,seed=seed)
    for sid in station_names:
        intent=attach_observing_instrument(intent,instrument_id='feed-'+sid,title='Приёмник '+sid,
            carrier_id=sid,position_m=[0.,0.,0.],quaternion_wxyz=[1.,0.,0.,0.],
            observation_contract={'available':True,'unavailable':[],'exclusive_resources':['front-end']})
    intent.provenance.update(**provenance,
        observables='simulated network delays', drive_and_noise='synthetic', correlation_latency='unknown')
    return intent


def make_world(intent):
    """Связать три антенны, три отдельных приёмника и цели одной общей программы."""
    world = World('network-world', title='Наземный интерферометр', model=intent)
    receivers = {}
    for station in intent.scenario.config['stations']:
        carrier = world.station(station['station_id'])
        feed = 'feed-' + carrier.name
        receivers[feed] = world.mount(feed, on=carrier)
    targets = {s['source_id']: world.source(s['source_id']) for s in intent.scenario.config['sources']}
    for goal in intent.goals.get_items():
        feeds = [receivers[name] for name in goal.parameters['instrument_ids']]
        world.observe(targets[goal.target_id], with_instrument=feeds, exposure=goal.duration_s, name=goal.name)
    return world.build()


INPUT_VERSIONS = {}


def make_project(ephemeris_path=None, eop_path=None, *, file_refs=None, scans=4):
    """Разделить типы сеансов до рестартов. Повтор учителя не создаёт нового семейства."""
    from planner.domain import ScenarioGeneratorConfig
    if not 4 <= scans <= 12:
        raise PlannerError('EXAMPLE_SCAN_COUNT', 'Для программы требуется от 4 до 12 сканов')
    def session(order, cadence, settle, count):
        return make_intent(ephemeris_path,eop_path,file_refs=file_refs,source_order=order,
                           cadence_s=cadence,settle_s=settle,scan_count=count)
    # Для семейства задаются порядок источников, доля горизонта на один скан (с),
    # время успокоения привода (с) и число сканов. В OOD добавлены длинные сеансы.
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


PROJECT_CODE = project_program(
    'learned-vlbi-schedule',
    inputs={'world': 'network-world', 'families': 'session-families'},
    region='learning',
    world=True,
)


def run_experiment(planner,project):
    """Разметить планы двойником, обучить сеть, сравнить её с GDS и исполнить контрольный сеанс."""
    world=project.get_item('network-world')
    families=project.get_item('session-families')
    # aps:region learning v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node instances
    instances=planner.generate_training_instances(families)
    # aps:node teacher
    teacher=planner.solve_teacher(instances,restarts=2,physical_checks=True)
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
    trained = planner.train(dataset, configuration={
        'profile': 'small-cpu',
        'seed': 42,
        'max_training_steps': 48,
        'max_validation_steps': 32,
    })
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
            parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите --ephemeris для новой постановки или --project с уже сохранёнными входами')))
        project=store.open(name)
        inputs = program_inputs(project, PROJECT_CODE, name='graph-schedule')
    else:
        project=store.open(name) if store.project_path(name).exists() else store.create(name)
        eop=args.eop or ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
        paths={'ephemeris':args.ephemeris,'eop':eop,**{key:eop.parent/key for key in CATALOGUES}}
        refs={key:store.put_artifact_file(name,path,role='project-input',
              media_type='application/octet-stream' if key=='ephemeris' else 'text/plain').to_dict() for key,path in paths.items()}
        inputs=make_project(eop_path=eop,file_refs=refs,scans=4 if args.scans is None else args.scans)
        add_project_inputs(project, inputs)
    from planner.storage.local_project_store import digest
    directory=store.project_path(name)/'runs'/digest(inputs.to_dict())[:24]
    directory.mkdir(parents=True,exist_ok=True)
    with MissionPlanner(project,artifact_store=store,run_directory=directory) as planner:
        values=run_experiment(planner,project)
        results={key:planner.materialize(obj) for key,obj in zip(
            ('plan','execution','measurements','estimate','dataset','training','benchmark','proposal'),values,strict=True)}
    store.save(name,project)
    print('Допуск обученной модели:', results['benchmark'].metrics['passed'])
    for case in results['benchmark'].records:
        learned=case['learned']
        print(case['split'],case['family_id'],learned.get('simulation_success'),learned.get('objectives'),
              (learned.get('search') or {}).get('fallback'),learned.get('error'))
    if args.output:
        args.output.write_text(json.dumps({k:v.to_dict() for k,v in results.items()},ensure_ascii=False))


if __name__ == "__main__":
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE, file_arguments={"eop_path": "eop"})
