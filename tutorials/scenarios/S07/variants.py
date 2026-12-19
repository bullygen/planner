"""Сравнить σ(UT1) при разной экспозиции после переноса Decision Transformer."""

from planner.client.study import sweep, world_input


def change_exposure(project, exposure_s):
    """Изменить наблюдения нового сеанса, сохранив метки и контрольные случаи S06."""
    world = world_input(project)
    for scan in world.data['observations']:
        scan['duration_s'] = exposure_s


def score(result):
    _, _, _, estimate, *_ = result
    return estimate.metrics['sigma_ut1_s']


if __name__ == '__main__':
    sweep(__file__, change_exposure, score, x='exposure_s', y='sigma_ut1_s', values=[20., 25., 30.])
