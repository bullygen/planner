"""Сравнить чувствительность радиометра при разных длительностях экспозиции ON."""
from planner.client.study import sweep, world_input


def change(project, value):
    from planner.presets.radiometer import without_unloads
    without_unloads(world_input(project, 'spacecraft'), world_input(project).data)
    for scan in world_input(project).data['observations']:
        if scan['target_id'] == 'synthetic-point':
            scan['duration_s'] = value


def score(result):
    return result[3].metrics["line_amplitude_sigma_jy"]


if __name__ == '__main__':
    sweep(__file__, change, score, x='exposure_s', y='line_amplitude_sigma_jy', values=[3.0, 4.0, 5.0])
