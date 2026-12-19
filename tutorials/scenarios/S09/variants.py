"""Выбрать общую полосу корреляции по ошибке оценки потока."""
from planner.client.study import sweep, world_input


def change(project, value):
    for component in ('body', 'second-body'):
        receiver = world_input(project, component).scenario.config['system_instruments']['receiver']
        stream = receiver['observation_contract']['instrument']['recording_streams'][0]
        stream['correlation_channel']['bandwidth_hz'] = value


def score(result):
    return result[3].metrics['max_flux_std_jy']


if __name__ == '__main__':
    sweep(__file__, change, score, x='bandwidth_hz', y='max_flux_std_jy', values=[200.0, 400.0])
