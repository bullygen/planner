"""Найти длительность скана с наименьшей неопределённостью UT1."""
from planner.client.study import sweep, world_input
from pathlib import Path
from planner.world_source import load_world_project
from planner.domain import Goals
from planner.errors import PlannerError
from planner.presets.geodesy import c04_orientation


def change(project, value):
    for scan in world_input(project).data['observations']:
        scan['duration_s'] = value


def score(result):
    plan, _, _, estimate = result
    view = plan.diagnostics.get('gds_search_view')
    if view:
        # В gds.json лежит тот же срез. У длинных доменов сохраняется признак partial.
        resources = {r['index']: r['name'] for r in view['resources']}
        for goal in view['goals']:
            links = [[resources.get(d['resource'], d['resource']) for d in mode] for mode in goal['modes']]
            print(goal['goal'], 'Ресурсы по режимам', links, 'Выбор GDS', goal['selected'])
    return dict(sigma_ut1_s=estimate.metrics['sigma_ut1_s'], idle_fraction=estimate.metrics['idle_fraction'])


def make_variant(ephemeris_path=None, eop_path=None, *, file_refs=None, scan_count=None, seed=None):
    """Повторить обход источников из мира, сохранив свойства станций и приёмников."""
    project = load_world_project(__file__)
    world = world_input(project).data
    item = world_input(project, 'BADARY')
    scene = item.scenario
    config = scene.config
    if seed is not None:
        item.seed = scene.seed = seed
    if scan_count is not None:
        if type(scan_count) is not int or scan_count < 1:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Число сканов должно быть положительным целым', field='scan_count', scenario='S03')
        scans = world['observations']
        scene.horizon_s = world['horizon_s'] = world['horizon_s'] / len(scans) * scan_count
        goals = Goals(name=item.goals.name)
        world['observations'] = []
        for i in range(scan_count):
            scan = scans[i % len(scans)]
            goal = item.goals.get(scan['id']).clone()
            goal.name = f'scan-{i + 1}'
            goals.add(goal)
            world['observations'].append(dict(scan, id=goal.name))
        item.goals = goals
    if ephemeris_path is not None or file_refs is not None:
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        config['eop'], identity = c04_orientation(scene.epoch_utc, eop_path, file_refs=file_refs)
        item.provenance['eop_sha256'] = identity['sha256']
        delay = config['science']['delay_model']
        if file_refs is not None:
            if ephemeris_path is not None:
                raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите один комплект входов ARIADNA', field='file_refs', scenario='S03')
            delay['file_refs'] = file_refs
        else:
            delay.pop('file_refs', None)
            delay['ephemeris_path'] = str(Path(ephemeris_path).expanduser().resolve(strict=True))
            delay['eop_path'] = str(Path(eop_path).expanduser().resolve(strict=True))
    return project


if __name__ == '__main__':
    sweep(__file__, change, score, x='exposure_s', y='sigma_ut1_s', values=[20.0, 25.0, 30.0])
