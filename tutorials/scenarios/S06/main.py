"""S06. Графовый Transformer, GDS и физическая проверка сеансов наземной РСДБ.

Веса обучаются на месте. До обучения фиксируются семейства задач, контрольные
выборки и критерии сравнения. Малый CPU-опыт проверяет путь данных до L4.
"""

import argparse
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.client.project_inputs import add_project_inputs, program_inputs, run_program
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.presets.geodesy import c04_orientation
from planner.world_source import load_world_project

variants = run_path(str(Path(__file__).with_name("variants.py")))
make_intent = variants["make_intent"]
make_world = variants["make_world"]
MANIFEST = json.loads(Path(__file__).with_name('aps-project.json').read_text(encoding='utf-8'))


def make_project(ephemeris_path=None, eop_path=None, **options):
    if ephemeris_path is not None or eop_path is not None or options:
        return make_variant(ephemeris_path, eop_path, **options)
    return load_world_project(__file__, 'world.py')


def make_variant(ephemeris_path=None, eop_path=None, *, file_refs=None, scans=4):
    """Продлить сеансы в их собственном порядке и согласовать геометрию с входами ARIADNA."""
    if type(scans) is not int or not 4 <= scans <= 12:
        raise PlannerError('EXAMPLE_SCAN_COUNT', 'Для программы требуется от 4 до 12 сканов')
    if ephemeris_path is not None and file_refs is not None:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Для геометрии и задержек нужен один закреплённый набор научных файлов')

    data = make_project().to_dict()
    data['name'] = 'graph-schedule'
    control = data['items']['earth-rotation-session']
    families = data['items']['session-families']['config']['generation']['families']
    world = data['items']['network-world']['data']
    for intent in [control, *(family['intent'] for family in families)]:
        scene = intent['scenario']
        config = scene['config']
        delay = config['science']['delay_model']
        if ephemeris_path is not None or file_refs is not None or eop_path is not None:
            if eop_path is None:
                import ariadna_data
                eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
            if ephemeris_path is not None:
                delay.pop('file_refs', None)
                delay['ephemeris_path'] = str(Path(ephemeris_path).resolve(strict=True))
                delay['eop_path'] = str(Path(eop_path).resolve(strict=True))
            elif file_refs is not None:
                delay['file_refs'] = file_refs
            # EOP для L2/L3 интерполируется на начало сеанса. L4 читает весь C04.
            config['eop'], identity = c04_orientation(scene['epoch_utc'], eop_path, file_refs=delay.get('file_refs'))
            intent['provenance']['eop_sha256'] = identity['sha256']

        # Во всех семействах первые четыре скана задают порядок обхода разных источников.
        goals = intent['goals']['items']
        count = len(goals)
        cadence_s = scene['horizon_s'] / count
        for index in range(count, count + scans - 4):
            goal = deepcopy(goals[f'scan-{index % 4 + 1}'])
            goal['name'] = f'scan-{index + 1}'
            goals[goal['name']] = goal
            if intent is control:
                world['observations'].append(dict(id=goal['name'], target_id=goal['target_id'],
                    duration_s=goal['duration_s'], instrument_ids=goal['parameters']['instrument_ids']))
        scene['horizon_s'] = cadence_s * len(goals)
    world['horizon_s'] = control['scenario']['horizon_s']
    return MissionProject.from_dict(data)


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

L1_SEARCH = {'variables': {'steps': 'train/configuration/max_training_steps'},
 'metrics': {'sigma_s': 'estimate/metrics/sigma_ut1_s'},
 'initial': [{'steps': 32}, {'steps': 48}],
 'generations': 2,
 'execution_kind': 'trainer'}


def next_population(rows):
    # Проверим промежуточный бюджет рядом с лучшим по неопределённости UT1.
    best = min(rows, key=lambda row: row['metrics']['sigma_s'])
    return [{'steps': best['values']['steps'] + 8}]


def main():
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
        inputs = program_inputs(project, MANIFEST, name='graph-schedule')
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
    run_program(main, make_project, MANIFEST, file_arguments={"eop_path": "eop"})
