"""Сравнить чувствительность радиометра при разных длительностях экспозиции ON."""
from planner.client.study import sweep, world_input
from planner.world_source import load_world_project
from planner.presets.radiometer import short_program, without_unloads


def change(project, value):
    without_unloads(world_input(project, 'spacecraft'), world_input(project).data)
    for scan in world_input(project).data['observations']:
        if scan['target_id'] == 'synthetic-point':
            scan['duration_s'] = value


def score(result):
    _, execution, _, spectrum = result
    torque = [abs(row['torque_x']) for row in execution.telemetry if 'torque_x' in row]
    return dict(line_amplitude_sigma_jy=spectrum.metrics['line_amplitude_sigma_jy'],
                peak_torque_x_nm=max(torque, default=None), channels=spectrum.metrics['spectral_bins'])


def make_variant(*, wheel_dumps=True, seed=None, on_off=True, spectrum=True):
    """Укоротить текущую программу, оставив в силе калибровку из world.py."""
    project = load_world_project(__file__)
    intent = world_input(project, 'spacecraft')
    if seed is not None:
        intent.seed = intent.snapshot.seed = seed
    world = world_input(project).data
    if not wheel_dumps or not on_off:
        without_unloads(intent, world)
    if not on_off:
        short_program(intent, world)
        world["horizon_s"] = intent.snapshot.horizon_s
        intent.snapshot.config['constraints'] = []
    elif not spectrum:
        intent.snapshot.config['science']['radiometer'].pop('line_spectrum', None)
    return project


if __name__ == '__main__':
    sweep(__file__, change, score, x='exposure_s', y='line_amplitude_sigma_jy', values=[3.0, 4.0, 5.0])
