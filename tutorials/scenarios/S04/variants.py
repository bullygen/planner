"""Подобрать общий порог обнаружения вспышек для двух приёмников."""
from planner.client.study import open_run, sweep, world_input
from planner.domain import TwinRunResult
from planner.world_source import load_world_project
from copy import deepcopy
from planner.errors import PlannerError
from planner.presets.tracking import delivery_order, set_session_horizon


def change(project, value):
    for component in ('body', 'second-body'):
        instruments = world_input(project, component).scenario.config['system_instruments']
        solar = instruments['receiver']['measurement_model']['science_config']['solar']
        registry = solar['context']['parameter_registry']
        threshold = next(p for p in registry['parameters'] if p['parameter_id'] == 'threshold')
        threshold.update(value=value, unit='W/m2')


def score(result):
    _, _, _, first, _, second = result
    instruments = (first.metrics, second.metrics)
    return dict(matched_events=sum(m['known_matched_events'] for m in instruments),
                false_alarms=sum(m['false_positive_detections'] for m in instruments))


def make_variant(*, rounds):
    """Продлить или ограничить текущую кривую и заявки по числу циклов."""
    if type(rounds) is not int or rounds < 2:
        raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Программе необходимы хотя бы два цикла', field='rounds', scenario='S04')
    project = load_world_project(__file__)
    world = world_input(project).data
    horizon = 82. + 20. * (rounds - 1)
    set_session_horizon(project, world, horizon)
    for component in ('body', 'second-body'):
        instruments = world_input(project, component).scenario.config['system_instruments']
        solar = instruments['receiver']['measurement_model']['science_config']['solar']
        context = solar['context']
        context['end_s'] = horizon
        context['events'] = [e for e in context['events'] if e['end_s'] <= horizon]
        parts = solar['source_model']['signal_segments']
        parts[:] = [p for p in parts if p['start_s'] < horizon]
        parts[-1]['end_s'] = horizon
    for field in ('observations', 'transfers'):
        rows = world[field]
        del rows[2 * rounds:]
        while len(rows) < 2 * rounds:
            row = deepcopy(rows[-2])
            row['id'] = row['id'].rsplit('-', 1)[0] + '-' + str(len(rows)//2 + 1)
            if field == 'transfers':
                row['observation_ids'] = [row['id'].removeprefix('send-')]
                row['deadline_s'] += 20.
            rows.append(row)
    world['constraints'] = delivery_order(world)
    return project


if __name__ == '__main__':
    best = sweep(__file__, change, score, x='threshold_w_m2', y='matched_events', values=[2e-11, 5e-11], maximize=True)

    # В совместном сеансе каждый физический двойник сохраняет свои ряды и единицы.
    with open_run(best['project']) as planner:
        for item in planner.project.get_items():
            if isinstance(item, TwinRunResult):
                twin = planner.materialize(item)
                print(twin.name, len(twin.telemetry), twin.telemetry_units)
