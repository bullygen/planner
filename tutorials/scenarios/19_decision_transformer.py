"""S07. Перенос Decision Transformer между семействами сеансов РСДБ.

Источником служит явно выбранный проект S06 с записанными действиями,
квитанциями L3 и научными исходами L4. В новом проекте хранятся собственные
входы, веса и результаты. Применение использует установленный внешний провайдер.
"""

from planner.client.training_archive import TrainingArchive
import argparse
import json
from pathlib import Path

from aps_decision_transformer import CASES, FEATURES, FORMAT, RETURN_SCALE_S, trajectory
from planner.program_source import project_program
from planner import MissionPlanner
from planner.client.project_inputs import add_project_inputs, apply_input_versions, program_inputs, run_program
from planner.domain import ArtifactRef, BenchmarkRun, DataProduct, DatasetManifest, ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_schema
from planner.plugins.science.astrometry.ariadna_inputs import references
from planner.storage.local_project_store import ProjectStore


def training_examples(source, project, dataset):
    """Вычитать только train. Неудача физического исполнения имеет явную цену −1."""
    archive = TrainingArchive(source, project)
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


def heldout_cases(source, project, reference):
    """Закрепить те же задачи и сохранённые предложения встроенного Transformer."""
    # GDS repair serializes an empty list of locks even for an unlocked source.
    archive = TrainingArchive(source, project)
    cases = archive.comparison_cases(reference, splits=('test', 'ood_test'))
    return DataProduct(name='transfer-holdouts', format_id=CASES, data=cases)


def prepare_new_session(project):
    """Построить сеанс на той же сети. Метки и контрольные случаи хранят условия исходного обучения."""
    session = project.get_item('earth-rotation-session')
    session.initial_schedule = None
    for goal in session.goals.get_items():
        goal.windows = []
    world = project.get_item('network-world')
    world.data_schema = system_schema()
    for observation in world.data['observations']:
        observation.pop('window_s', None)
    return apply_input_versions(project, INPUT_VERSIONS)


def make_project(*, source_root=None, source_project='s06-graph-transformer', file_refs=None, packet=None):
    """Скопировать измеренные обучающие последовательности и физические входы независимых сеансов."""
    if packet is not None:
        if source_root is not None:
            raise ValueError('Выберите один источник входов опыта')
        project=MissionProject.from_dict(json.loads(Path(packet).read_bytes()))
        for name, format_id in (('training-trajectories', FORMAT), ('transfer-holdouts', CASES),
                                ('network-world', 'experiment-system-1.0')):
            product = project.get_item(name)
            if not isinstance(product, DataProduct) or product.format_id != format_id:
                raise PlannerError('INPUTS_REQUIRED', f'В пакете нужен объект {name} формата {format_id}')
        corpus = project.get_item('training-trajectories')
        cases = project.get_item('transfer-holdouts')
        if not corpus.data.get('dataset_id') or corpus.data['dataset_id'] != cases.data.get('dataset_id'):
            raise ValueError('Траектории и контрольные случаи должны ссылаться на один исходный набор S06')
        session = project.get_item('earth-rotation-session')
        if not isinstance(session, ExperimentIntent):
            raise PlannerError('INPUTS_REQUIRED', 'В пакете нужен сеанс earth-rotation-session типа ExperimentIntent')
        science = session.scenario.to_dict()['config'].get('science')
        if not isinstance(science, dict) or not isinstance(science.get('delay_model'), dict):
            raise PlannerError('INPUTS_REQUIRED', 'Для сеанса в пакете нужна модель задержек ARIADNA')
        pinned = references(science['delay_model'])
        if {key: ref.to_dict() for key, ref in pinned.items()} != file_refs:
            raise ValueError('Для подготовки нужны те же закреплённые файлы ARIADNA, что и в пакете S06')
        return prepare_new_session(project)
    if source_root is None:
        raise ValueError('Для создания входов передайте хранилище S06 или закреплённый пакет')
    store=ProjectStore(source_root); original=store.open(source_project)
    dataset,=[v for v in original.get_items() if isinstance(v,DatasetManifest)]
    bench,=[v for v in original.get_items() if isinstance(v,BenchmarkRun) and v.dataset_hash==dataset.manifest['dataset_id']]
    with MissionPlanner(original,artifact_store=store) as reader:
        corpus=training_examples(store,original,reader.materialize(dataset))
        holdouts=heldout_cases(store,original,reader.materialize(bench))
    physical=original.get_item('earth-rotation-session').clone()
    if file_refs is not None and file_refs!=physical.scenario.to_dict()['config']['science']['delay_model']['file_refs']:
        raise ValueError('Нужны те же версии файлов астрометрии, что и при разметке')
    world=original.get_item('network-world').clone()
    project=MissionProject(name='return-conditioned-sessions')
    for item in (physical,world,corpus,holdouts):
        project.add_item(item)
    return prepare_new_session(project)


INPUT_VERSIONS = {}

PROJECT_CODE = project_program(
    'decision-transfer',
    inputs={'world': 'network-world', 'trajectories': 'training-trajectories', 'holdouts': 'transfer-holdouts'},
    region='transfer',
)


def run_experiment(planner,project):
    """Два бюджета по 32 обновления. Исходные train-веса проходят отдельный этап адаптации."""
    world=project.get_item('network-world')
    trajectories=project.get_item('training-trajectories')
    holdouts=project.get_item('transfer-holdouts')
    # aps:region transfer v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node pretrain
    base=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'sweep-east','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node scratch
    scratch=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'paired-arcs','updates':32,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node adapt
    adapted=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,initial_model=base,
        parameters={'family':'paired-arcs','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node proposal
    proposal=planner.propose(intent,model_entry=adapted,sandbox=True)
    # aps:node repair
    repaired=planner.repair(proposal)
    # aps:node check
    checked=planner.check(repaired)
    # aps:node execute
    execution=planner.simulate(checked, seed=42)
    # aps:node measure
    delays=planner.synthesize(execution,seed=42)
    # aps:node estimate
    estimate=planner.infer(delays)
    # aps:node comparison
    comparison=planner.run_task(holdouts,task='compare_decision_policies',scratch=scratch,adapted=adapted)
    # aps:end transfer
    return checked,execution,delays,estimate,base,scratch,adapted,proposal,comparison


def stage_inputs(store,name,project_root,source_name):
    source=ProjectStore(project_root)
    inputs=make_project(source_root=project_root,source_project=source_name)
    refs=inputs.get_item('earth-rotation-session').scenario.to_dict()['config']['science']['delay_model']['file_refs']
    for raw in refs.values():
        ref=ArtifactRef.from_dict(raw)
        store.put_artifact_file(name,source.artifact_path(source_name,ref),role=ref.role,media_type=ref.media_type,expected_reference=ref)
    return inputs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    parser.add_argument('--project',default='s07-decision-transformer')
    parser.add_argument('--source-root',type=Path,help='Хранилище с траекториями для нового опыта')
    parser.add_argument('--source-project',default='s06-graph-transformer')
    parser.add_argument('--export-inputs',type=Path,help='Выгрузить только конфигурации для ограниченной подготовки в приложении')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.export_inputs is not None:
        if args.source_root is not None:
            inputs=make_project(source_root=args.source_root,source_project=args.source_project)
        else:
            saved=ProjectStore(args.data_root).open(args.project)
            inputs = program_inputs(saved, PROJECT_CODE, name='return-conditioned-sessions')
        args.export_inputs.write_text(json.dumps(inputs.to_dict(),ensure_ascii=False))
        return
    store=ProjectStore(args.data_root); name=args.project
    if not store.project_path(name).is_dir() and args.source_root is None:
        parser.error('Для нового проекта укажите --source-root с исходными траекториями')
    project=store.open(name) if store.project_path(name).exists() else store.create(name)
    if args.source_root:
        inputs=stage_inputs(store,name,args.source_root,args.source_project)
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
    run_program(main, make_project, PROJECT_CODE, file_arguments={"packet": "study"}, exclude_refs=("study",))
