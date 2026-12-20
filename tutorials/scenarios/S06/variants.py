"""Сравнить σ(UT1) при разном времени успокоения приводов контрольной сети."""

from copy import deepcopy

from planner.client.study import open_run, sweep, world_input
from planner.domain import BenchmarkRun, DatasetManifest, TrainingRun
from planner.errors import PlannerError
from pathlib import Path
from planner.domain import MissionProject
from planner.presets.geodesy import c04_orientation
from planner.world_source import load_world_project


def control_session(project, settle_s, *, scan_count=None, source_order=None, cadence_s=None, seed=None):
    """Изменить контрольный сеанс. Семейства для обучения и проверки остаются прежними."""
    world = world_input(project).data
    model = project.get_item(world['model_bindings'][0]['input_ref'])
    scene = model.scenario
    for station in scene.config['stations']:
        station['settle_s'] = settle_s
    if seed is not None:
        model.seed = scene.seed = scene.config['gds']['seed'] = seed
    scans = world['observations']
    if scan_count is not None:
        if type(scan_count) is not int or scan_count < 1:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Число сканов должно быть положительным целым', field='scan_count', scenario='S06')
        if cadence_s is None:
            cadence_s = world['horizon_s'] / len(scans)
        original = list(scans)
        for i in range(len(scans), scan_count):
            scans.append(dict(deepcopy(original[i % len(original)]), id=f'scan-{i + 1}'))
        del scans[scan_count:]
    if source_order is not None:
        sources = scene.config['sources']
        targets = [sources[i]['source_id'] for i in source_order]
        if not targets:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите хотя бы один источник', field='source_order', scenario='S06')
        for i, scan in enumerate(scans):
            scan['target_id'] = targets[i % len(targets)]
    if cadence_s is not None:
        scene.horizon_s = world['horizon_s'] = cadence_s * len(scans)


def score(result):
    _, _, _, estimate = result
    return dict(sigma_ut1_s=estimate.metrics['sigma_ut1_s'])


def make_variant(ephemeris_path=None, eop_path=None, *, file_refs=None, scans=4):
    """Продлить сеансы в их собственном порядке и согласовать геометрию с входами ARIADNA."""
    if type(scans) is not int or not 4 <= scans <= 12:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Для программы требуется от 4 до 12 сканов', field='scans', scenario='S06', actual=scans, expected=[4, 12])
    if ephemeris_path is not None and file_refs is not None:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Для геометрии и задержек нужен один закреплённый набор научных файлов', field='file_refs', scenario='S06')

    project = load_world_project(__file__)
    data = project.to_dict()
    data['name'] = 'graph-schedule'
    world = data['items'][world_input(project).name]['data']
    control = data['items'][world['model_bindings'][0]['input_ref']]
    families = data['items']['session-families']['config']['generation']['families']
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


# Для внешнего поиска передайте параметры в remote.population и функцию в search.run.
search_parameters = {'variables': {'steps': 'train/configuration/max_training_steps'},
 'metrics': {'sigma_s': 'estimate/metrics/sigma_ut1_s'},
 'initial': [{'steps': 32}, {'steps': 48}],
 'generations': 2,
 'execution_kind': 'trainer'}


def propose_next(rows):
    # Проверим промежуточный бюджет рядом с лучшим по неопределённости UT1.
    best = min(rows, key=lambda row: row['metrics']['sigma_s'])
    return [{'steps': best['values']['steps'] + 8}]


def inspect_training(best, directory=None):
    """Прочитать сохранённые результаты обучения без запуска модели."""
    with open_run(best['project'], directory) as planner:
        for item in planner.project.get_items():
            if isinstance(item, DatasetManifest):
                print('Набор данных', item.name, planner.materialize(item).manifest['dataset_id'])
            elif isinstance(item, TrainingRun):
                print('Состояние обучения', item.state)
            elif isinstance(item, BenchmarkRun):
                print('Проверка модели', planner.materialize(item).metrics['passed'])


if __name__ == '__main__':
    best = sweep(__file__, control_session, score, x='settle_s', y='sigma_ut1_s', values=[1., 2., 3.])
    inspect_training(best)
