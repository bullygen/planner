"""Подобрать общий порог обнаружения вспышек для двух приёмников."""
from planner.client.study import sweep, world_input


def change(project, value):
    for component in ('body', 'second-body'):
        instruments = world_input(project, component).scenario.config['system_instruments']
        solar = instruments['receiver']['measurement_model']['science_config']['solar']
        registry = solar['context']['parameter_registry']
        threshold = next(p for p in registry['parameters'] if p['parameter_id'] == 'threshold')
        threshold.update(value=value, unit='W/m2')


def score(result):
    return sum(estimate.metrics['known_matched_events'] for estimate in (result[3], result[5]))


if __name__ == '__main__':
    sweep(__file__, change, score, x='threshold_w_m2', y='matched_events', values=[2e-11, 5e-11], maximize=True)
