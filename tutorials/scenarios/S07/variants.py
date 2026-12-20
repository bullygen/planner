"""Сравнить σ(UT1) при разной экспозиции после переноса Decision Transformer."""

from planner.client.study import open_run, sweep, world_input
from planner.domain import TrainingRun
import json
from pathlib import Path
from planner.client.training_archive import TrainingArchive
from planner import MissionPlanner
from planner.domain import DataProduct, ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_schema
from planner.plugins.science.astrometry.ariadna_inputs import references
from planner.storage.local_project_store import ProjectStore


def change_exposure(project, exposure_s):
    """Изменить наблюдения нового сеанса, сохранив метки и контрольные случаи S06."""
    world = world_input(project)
    for scan in world.data['observations']:
        scan['duration_s'] = exposure_s


def score(result):
    plan, _, _, estimate, comparison = result
    return dict(sigma_ut1_s=estimate.metrics['sigma_ut1_s'], checked_actions=len(plan.actions),
                comparison=comparison.name)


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


def make_variant(*, source_root=None, source_project='s06-graph-transformer', file_refs=None, packet=None):
    """Скопировать измеренные обучающие последовательности и физические входы независимых сеансов."""
    if packet is not None:
        from aps_decision_transformer import CASES, FORMAT
        if source_root is not None:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Выберите один источник входов опыта', field='source_root, packet', scenario='S07')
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
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Для создания входов передайте хранилище S06 или закреплённый пакет', field='source_root, packet', scenario='S07')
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


# Для внешнего поиска передайте параметры в remote.population и функцию в search.run.
search_parameters = {'variables': {'rate': 'adapt/parameters/learning_rate'},
 'metrics': {'sigma_s': 'estimate/metrics/sigma_ut1_s'},
 'initial': [{'rate': 0.0005}, {'rate': 0.001}],
 'generations': 2,
 'execution_kind': 'trainer'}


def propose_next(rows):
    # Одно уточнение вблизи лучшей скорости. Качество переноса оцениваем отдельно на holdouts.
    best = min(rows, key=lambda row: row['metrics']['sigma_s'])
    rate = best['values']['rate']
    return [{'rate': rate * 0.8}, {'rate': rate * 1.2}]


def inspect_training(best, directory=None):
    """Прочитать сохранённые результаты обучения без запуска модели."""
    with open_run(best['project'], directory) as planner:
        for item in planner.project.get_items():
            if isinstance(item, TrainingRun):
                print('Модель', item.name, item.state, item.metrics['steps'])
        comparison = planner.materialize(planner.project.get_item(best['comparison']))
        print('Изменение СКО UT1 после переноса, с', comparison.metrics['adapted_minus_scratch_sigma_ut1_s'])


if __name__ == '__main__':
    best = sweep(__file__, change_exposure, score, x='exposure_s', y='sigma_ut1_s', values=[20., 25., 30.])

    inspect_training(best)
