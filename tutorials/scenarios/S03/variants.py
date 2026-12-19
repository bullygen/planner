"""Найти длительность скана с наименьшей неопределённостью UT1."""
from planner.client.study import sweep, world_input


def change(project, value):
    for scan in world_input(project).data['observations']:
        scan['duration_s'] = value


def score(result):
    return result[3].metrics['sigma_ut1_s']


if __name__ == '__main__':
    sweep(__file__, change, score, x='exposure_s', y='sigma_ut1_s', values=[20.0, 25.0, 30.0])
