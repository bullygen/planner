"""S07. Перенос Decision Transformer между семействами сеансов РСДБ.

Источником служит комплектный корпус или выбранный проект S06 с действиями,
квитанциями L3 и научными исходами L4. В новом проекте хранятся собственные
входы, веса и результаты. Применение использует установленный внешний провайдер.
"""

import argparse
import json
from pathlib import Path

from planner.client.study import world_input
from planner.client.training_archive import TrainingArchive
from planner.program_source import experiment
from planner.world_source import load_world_project
from planner import MissionPlanner
from planner.client.project_inputs import add_project_inputs, program_inputs, run_program
from planner.domain import ArtifactRef, DataProduct, ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_schema
from planner.plugins.science.astrometry.ariadna_inputs import references
from planner.storage.local_project_store import ProjectStore


def training_examples(archive, dataset):
    """Вычитать только train. Неудача физического исполнения имеет явную цену −1."""
    from aps_decision_transformer import FEATURES, FORMAT, RETURN_SCALE_S, trajectory
    episodes, rejected = [], []
    for episode in archive.episodes(dataset, split='train'):
        sigma = None
        if episode.executed is True and episode.status == 'complete':
            sigma = episode.metric('ut1_uncertainty', unit='s')
            if sigma is None or sigma <= 0:
                rejected.append([episode.name, '1812_NO_UT1_PRECISION'])
                continue
            reward = 1. / (1. + sigma / RETURN_SCALE_S)
        elif episode.executed is False and episode.status == 'simulation_failure':
            reward = -1.
        else:
            rejected.append([episode.name, episode.status])
            continue
        episodes.append(dict(episode.trajectory(trajectory), return_to_go=reward, sigma_ut1_s=sigma))
    return DataProduct(name='training-trajectories', format_id=FORMAT, data={
        'dataset_id': dataset.manifest['dataset_id'], 'features': list(FEATURES), 'return_scale_s': RETURN_SCALE_S,
        'episodes': episodes, 'excluded': rejected, 'episode_index_sha256': archive.episode_index(dataset).sha256})


def heldout_cases(archive, reference):
    """Закрепить те же задачи и сохранённые предложения встроенного Transformer."""
    # При ремонте GDS записывает пустой список фиксаций, если исходный план свободен.
    from aps_decision_transformer import CASES
    cases = archive.comparison_cases(reference, splits=('test', 'ood_test'))
    return DataProduct(name='transfer-holdouts', format_id=CASES, data=cases)


def session_model(project):
    """Модель задана привязкой мира, её имя можно изменить на доске."""
    try:
        binding = world_input(project).data['model_bindings'][0]
        session = project.get_item(binding['input_ref'])
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise PlannerError('INPUTS_REQUIRED', 'Нужен один мир с привязкой антенной сети') from error
    if not isinstance(session, ExperimentIntent):
        raise PlannerError('INPUTS_REQUIRED', 'Нужна модель сеанса типа ExperimentIntent')
    return session


def prepare_new_session(project):
    """Построить сеанс на той же сети. Метки и контрольные случаи хранят условия исходного обучения."""
    session = session_model(project)
    session.initial_schedule = None
    for goal in session.goals.get_items():
        goal.windows = []
    world = world_input(project)
    world.data_schema = system_schema()
    for observation in world.data['observations']:
        observation.pop('window_s', None)
    return project


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(*, source_root=None, source_project='s06-graph-transformer', file_refs=None, packet=None):
    """Скопировать измеренные обучающие последовательности и физические входы независимых сеансов."""
    if packet is not None:
        from aps_decision_transformer import CASES, FORMAT
        if source_root is not None:
            raise PlannerError('EXAMPLE_TRANSFER_SOURCE', 'Выберите один источник входов опыта')
        project=MissionProject.from_dict(json.loads(Path(packet).read_bytes()))
        for name, format_id in (('training-trajectories', FORMAT), ('transfer-holdouts', CASES)):
            product = project.get_item(name)
            if not isinstance(product, DataProduct) or product.format_id != format_id:
                raise PlannerError('INPUTS_REQUIRED', f'В пакете нужен объект {name} формата {format_id}')
        corpus = project.get_item('training-trajectories')
        cases = project.get_item('transfer-holdouts')
        if not corpus.data.get('dataset_id') or corpus.data['dataset_id'] != cases.data.get('dataset_id'):
            raise PlannerError('EXAMPLE_TRANSFER_DATASET', 'Траектории и контрольные случаи должны ссылаться на один исходный набор S06')
        session = session_model(project)
        science = session.scenario.to_dict()['config'].get('science')
        if not isinstance(science, dict) or not isinstance(science.get('delay_model'), dict):
            raise PlannerError('INPUTS_REQUIRED', 'Для сеанса в пакете нужна модель задержек ARIADNA')
        pinned = references(science['delay_model'])
        if {key: ref.to_dict() for key, ref in pinned.items()} != file_refs:
            raise PlannerError('EXAMPLE_TRANSFER_FILES', 'Для подготовки нужны те же закреплённые файлы ARIADNA, что и в пакете S06')
        return prepare_new_session(project)
    if source_root is None:
        raise PlannerError('EXAMPLE_TRANSFER_SOURCE', 'Для создания входов передайте хранилище S06 или закреплённый пакет')
    store = ProjectStore(source_root)
    original = store.open(source_project)
    archive = TrainingArchive(store, original)
    dataset, bench = archive.dataset_and_comparison()
    with MissionPlanner(original,artifact_store=store) as reader:
        corpus=training_examples(archive, reader.materialize(dataset))
        holdouts=heldout_cases(archive, reader.materialize(bench))
    physical=session_model(original).clone()
    if file_refs is not None and file_refs!=physical.scenario.to_dict()['config']['science']['delay_model']['file_refs']:
        raise PlannerError('EXAMPLE_TRANSFER_FILES', 'Нужны те же версии файлов астрометрии, что и при разметке')
    world=world_input(original).clone()
    project=MissionProject(name='return-conditioned-sessions')
    for item in (physical,world,corpus,holdouts):
        project.add_item(item)
    return prepare_new_session(project)


@experiment('decision-transfer')
def run_experiment(planner,project):
    """Два бюджета по 32 обновления. Исходные train-веса проходят отдельный этап адаптации."""
    world=project.get_item('network-world')
    trajectories=project.get_item('training-trajectories')
    holdouts=project.get_item('transfer-holdouts')
    program = planner.prepare(world)
    pretrain=planner.train(program,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'sweep-east','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    scratch=planner.train(program,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'paired-arcs','updates':32,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    adapt=planner.train(program,module='vlbi-decision-transformer',training_data=trajectories,initial_model=pretrain,
        parameters={'family':'paired-arcs','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    proposal=planner.propose(program,model_entry=adapt,sandbox=True)
    repair=planner.repair(proposal)
    check=planner.check(repair)
    execute=planner.simulate(check, seed=42)
    measure=planner.synthesize(execute,seed=42)
    estimate=planner.infer(measure)
    comparison=planner.run_task(holdouts,task='compare_decision_policies',scratch=scratch,adapted=adapt)
    return check,execute,measure,estimate,pretrain,scratch,adapt,proposal,comparison

L1_SEARCH = {'variables': {'rate': 'adapt/parameters/learning_rate'},
 'metrics': {'sigma_s': 'estimate/metrics/sigma_ut1_s'},
 'initial': [{'rate': 0.0005}, {'rate': 0.001}],
 'generations': 2,
 'execution_kind': 'trainer'}


def next_population(rows):
    # Одно уточнение вблизи лучшей скорости. Качество переноса оцениваем отдельно на holdouts.
    best = min(rows, key=lambda row: row['metrics']['sigma_s'])
    rate = best['values']['rate']
    return [{'rate': rate * 0.8}, {'rate': rate * 1.2}]


def stage_inputs(store,name,project_root,source_name):
    source=ProjectStore(project_root)
    inputs=make_project(source_root=project_root,source_project=source_name)
    refs=session_model(inputs).scenario.to_dict()['config']['science']['delay_model']['file_refs']
    for raw in refs.values():
        ref=ArtifactRef.from_dict(raw)
        store.put_artifact_file(name,source.artifact_path(source_name,ref),role=ref.role,media_type=ref.media_type,expected_reference=ref)
    return inputs


def stage_bundled_inputs(store, name, ephemeris, eop):
    """Для комплектного корпуса проверить версии файлов, на которых получены метки."""
    if eop is None:
        import ariadna_data
        eop = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
    inputs = make_project()
    delay = session_model(inputs).scenario.to_dict()['config']['science']['delay_model']
    for key, ref in references(delay).items():
        path = {'ephemeris': ephemeris, 'eop': eop}.get(key, eop.parent / key)
        store.put_artifact_file(name, path, role=ref.role, media_type=ref.media_type, expected_reference=ref)
    return inputs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    parser.add_argument('--project',default='s07-decision-transformer')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--ephemeris',type=Path,help='JPL для запуска с комплектным корпусом')
    parser.add_argument('--eop',type=Path,help='C04 и каталог с остальными файлами ARIADNA')
    source.add_argument('--source-root',type=Path,help='Хранилище с траекториями для нового опыта')
    parser.add_argument('--source-project',default='s06-graph-transformer')
    parser.add_argument('--export-inputs',type=Path,help='Выгрузить только конфигурации для ограниченной подготовки в приложении')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.eop is not None and args.ephemeris is None:
        parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Для --eop требуется --ephemeris')))
    store = ProjectStore(args.data_root)
    name = args.project
    exists = store.project_path(name).is_dir()
    if args.export_inputs is not None:
        if args.source_root is not None:
            inputs=make_project(source_root=args.source_root,source_project=args.source_project)
        elif not exists or args.ephemeris is not None:
            inputs=make_project()
        else:
            saved=store.open(name)
            inputs = program_inputs(saved, run_experiment, name='return-conditioned-sessions')
        args.export_inputs.write_text(json.dumps(inputs.to_dict(),ensure_ascii=False))
        return
    if not exists and args.source_root is None and args.ephemeris is None:
        parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите --ephemeris для комплектного корпуса или --source-root для своего опыта S06')))
    project=store.open(name) if exists else store.create(name)
    if args.source_root:
        inputs=stage_inputs(store,name,args.source_root,args.source_project)
        add_project_inputs(project, inputs)
    elif args.ephemeris:
        inputs=stage_bundled_inputs(store,name,args.ephemeris,args.eop)
        add_project_inputs(project, inputs)
    directory=store.project_path(name)/'runs'/'decision-transfer'
    directory.mkdir(parents=True,exist_ok=True)
    with MissionPlanner(project,artifact_store=store,run_directory=directory) as planner:
        result=run_experiment(planner,project)
        values={key:planner.materialize(v).to_dict() for key,v in zip(
            ('plan','execution','measurements','estimate','base','scratch','adapted','proposal','benchmark'),result,strict=True)}
    store.save(name,project)
    print('Контрольные сеансы:',[(r['family_id'],{m:r[m].get('objectives') for m in ('gds','graph','scratch','learned')})
                                 for r in values['benchmark']['records']])
    if args.output:
        args.output.write_text(json.dumps(values,ensure_ascii=False))


if __name__ == "__main__":
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, run_experiment, file_arguments={"packet": "study"}, exclude_refs=("study",))
