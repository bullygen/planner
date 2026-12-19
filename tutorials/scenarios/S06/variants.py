"""Сравнить σ(UT1) при разном времени успокоения приводов контрольной сети."""

from copy import deepcopy

from planner.client.study import sweep, world_input
from planner.errors import PlannerError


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
            raise PlannerError('EXAMPLE_SCAN_COUNT', 'Число сканов должно быть положительным целым')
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
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите хотя бы один источник')
        for i, scan in enumerate(scans):
            scan['target_id'] = targets[i % len(targets)]
    if cadence_s is not None:
        scene.horizon_s = world['horizon_s'] = cadence_s * len(scans)


def score(result):
    _, _, _, estimate, *_ = result
    return estimate.metrics['sigma_ut1_s']


if __name__ == '__main__':
    sweep(__file__, control_session, score, x='settle_s', y='sigma_ut1_s', values=[1., 2., 3.])
