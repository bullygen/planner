"""Короткие аналитические маски: без каталога, сети, полного сеанса и ПВЗ."""

import math
from types import SimpleNamespace

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna import antenna
from mission_planner.physics.antenna.antenna_horizon import cap_margin
from mission_planner.physics.antenna.antenna_horizon import horizon_mask
from mission_planner.ports.runtime_budget import install_budget


def view(monkeypatch, position, *, mask=(), start=0., end=4., step_s=5., options=None, retain=True):
    monkeypatch.setattr(antenna, 'az_el', lambda *args: position(args[3]) if callable(position) else position)
    station = {'min_elevation_deg': 10., 'horizon_mask_deg': mask}
    if options is not None:
        station['visibility_numerics'] = options
    return antenna.visibility({}, station, 'unused', start, end, (), step_s=step_s, retain_samples=retain)


def test_opposite_obstacle_does_not_close_whole_sky(monkeypatch):
    mask = [[0., 10.], [170., 10.], [180., 80.], [190., 10.], [360., 10.]]
    result = view(monkeypatch, (0., 30.), mask=mask)
    assert result['visible']
    assert result['elevation_margin_deg'] == pytest.approx(20 - math.degrees(7.4e-5) * 2)
    assert not view(monkeypatch, (180., 30.), mask=mask)['visible']
    assert result['sample_count'] == len(result['times_s']) == 2


def test_narrow_obstacle_between_samples_is_rejected(monkeypatch):
    mask = [[0., 10.], [179.99, 10.], [180., 70.], [180.01, 10.], [360., 10.]]
    result = view(monkeypatch, lambda t: (179.5 + t / 2, 50.), mask=mask, end=2.,
                  options={'angular_speed_bound_rad_s': math.radians(1)})
    # Оба отсчёта свободны, но между ними луч проходит препятствие.
    assert len(result['times_s']) == 2
    assert all(abs(az - 180.) == .5 for az, _ in result['az_el_deg'])
    assert not result['visible']


@pytest.mark.parametrize('azimuth', [.001, 359.999, -.001, 720.001])
def test_mask_wraps_across_north(monkeypatch, azimuth):
    mask = [[0., 70.], [.0001, 10.], [359.9999, 10.], [360., 70.]]
    assert not view(monkeypatch, (azimuth, 50.), mask=mask)['visible']


def test_local_linear_height_and_zero_duration(monkeypatch):
    result = view(monkeypatch, (45., 40.), mask=[[0., 10.], [90., 50.], [360., 10.]], end=0.)
    assert result['visible'] and result['elevation_margin_deg'] == 10.
    assert result['times_s'] == [0.] and result['sample_count'] == 1


@pytest.mark.parametrize('el,radius', [(89.999, .01), (-89.999, .01), (90., 0.), (20., 180.)])
def test_cap_including_a_pole_uses_all_azimuths(el, radius):
    minimum, knots, heights = horizon_mask({'min_elevation_deg': -90.,
        'horizon_mask_deg': [[0., 10.], [180., 85.], [360., 10.]]})
    assert cap_margin(0., el, radius, minimum, knots, heights) == pytest.approx(max(-90., el - radius) - 85.)


def test_cap_bound_contains_directions_on_its_boundary():
    """Независимая 3D конструкция круга, включая высокий склон маски."""
    minimum, knots, heights = horizon_mask({'min_elevation_deg': 10.,
        'horizon_mask_deg': [[0., 65.], [5., 10.], [180., 25.], [355., 10.], [360., 65.]]})
    for azimuth, elevation, radius in [(359., 45., 2.), (2., 70., 1.), (180., 88., 3.)]:
        az, el, r = map(math.radians, (azimuth, elevation, radius))
        direction = (math.cos(el)*math.cos(az), math.cos(el)*math.sin(az), math.sin(el))
        north = (-math.sin(el)*math.cos(az), -math.sin(el)*math.sin(az), math.cos(el))
        east = (-math.sin(az), math.cos(az), 0.)
        bound = cap_margin(azimuth, elevation, radius, minimum, knots, heights)
        for index in range(12):
            phase = index * math.pi / 6
            point = [math.cos(r)*d + math.sin(r)*(math.cos(phase)*n + math.sin(phase)*e)
                     for d, n, e in zip(direction, north, east)]
            a = math.degrees(math.atan2(point[1], point[0])) % 360
            e = math.degrees(math.asin(point[2]))
            # Интерполяция от определения сегмента, без вызова helper из кода.
            segment = next(i for i in range(len(knots)-1) if knots[i] <= a <= knots[i+1])
            h = heights[segment] + (heights[segment+1]-heights[segment]) * (a-knots[segment]) / (knots[segment+1]-knots[segment])
            assert bound <= e - max(minimum, h) + 1e-12


@pytest.mark.parametrize('mask', [None, {}, [[0., 1.]], [[0., 1.], [360., 2.]],
    [[0., 1.], [10., 4.], [9., 2.], [360., 1.]], [[0., 1.], [0., 4.], [360., 1.]],
    [[0., 1.], [180., float('nan')], [360., 1.]], [[0., 1.], [180., 91.], [360., 1.]],
    [[0., 1.], [360., True]], [[0., 1.], [360., 1., 0.]], [[0., 1.], [float('inf'), 1.]]])
def test_bad_mask_fails_before_geometry(monkeypatch, mask):
    monkeypatch.setattr(antenna, 'az_el', lambda *args: pytest.fail('геометрия не должна запускаться'))
    with pytest.raises(PlannerError, match='HORIZON_MASK_INVALID'):
        antenna.visibility({}, {'min_elevation_deg': 10., 'horizon_mask_deg': mask}, '', 0., 1., ())


@pytest.mark.parametrize('options', [{'angular_speed_bound_rad_s': 0.}, {'angular_speed_bound_rad_s': True},
    {'angular_speed_bound_rad_s': float('nan')}, {'memory_budget_bytes': 1.5}, {'memory_budget_bytes': False},
    {'unknown': 1}, None])
def test_invalid_numerics(monkeypatch, options):
    with pytest.raises(PlannerError, match='VISIBILITY_NUMERICS_INVALID'):
        antenna.visibility({}, {'min_elevation_deg': 10., 'visibility_numerics': options}, '', 0., 1., ())


@pytest.mark.parametrize('start,end,step', [(0., 1., 0.), (0., float('inf'), 1.), (2., 1., 1.),
    (False, 1., 1.), (0., 1., float('nan')), (-1e308, 1e308, 1.)])
def test_invalid_times(start, end, step):
    with pytest.raises(PlannerError, match='TIME_INVALID'):
        antenna.visibility({}, {'min_elevation_deg': 10.}, '', start, end, (), step_s=step)


def test_diagnostic_memory_rejected_before_geometry(monkeypatch):
    monkeypatch.setattr(antenna, 'az_el', lambda *args: pytest.fail('геометрия не должна запускаться'))
    with pytest.raises(PlannerError, match='VISIBILITY_MEMORY_BUDGET'):
        antenna.visibility({}, {'min_elevation_deg': 10.}, '', 0., 1e9, (), step_s=1e-3)


def test_streaming_result_agrees_without_retaining_samples(monkeypatch):
    options = {'memory_budget_bytes': 10000}
    sampled = view(monkeypatch, (30., 40.), options=options)
    streamed = view(monkeypatch, (30., 40.), options={'memory_budget_bytes': 1}, retain=False)
    assert streamed['elevation_margin_deg'] == sampled['elevation_margin_deg']
    assert streamed['sample_count'] == sampled['sample_count']
    assert streamed['times_s'] == streamed['az_el_deg'] == [] and not streamed['samples_retained']


def test_job_budget_cannot_be_overridden_and_cancellation_is_checked(monkeypatch):
    def cancelled():
        raise PlannerError('COMPUTE_BUDGET_EXHAUSTED', 'test')
    install_budget(SimpleNamespace(limits={'rss_bytes': 1}, check=cancelled))
    try:
        with pytest.raises(PlannerError, match='VISIBILITY_MEMORY_BUDGET'):
            view(monkeypatch, (0., 30.), options={'memory_budget_bytes': 10000})
        with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
            view(monkeypatch, (0., 30.), retain=False)
    finally:
        install_budget(None)


def test_horizon_help_exposes_shared_ground_geometry_and_units():
    from mission_planner.domain.configuration_help import configuration_help
    paths={('config','stations','*','horizon_mask_deg'),
           ('config','stations','*','visibility_numerics'),
           ('config','stations','*','visibility_numerics','angular_speed_bound_rad_s'),
           ('config','stations','*','visibility_numerics','memory_budget_bytes')}
    rows = [r for r in configuration_help()['entries'] if r['owner']=='ScenarioSnapshot' and tuple(r['path']) in paths]
    assert len(rows) == 4 and all(r['scenarios'] == ['antennaarray', 'svlbi'] for r in rows)
    assert next(r for r in rows if r['path'][-1] == 'angular_speed_bound_rad_s')['unit'] == 'rad/s'


def test_two_astrometric_samples_use_the_same_contract():
    """Две синтетические точки IAU, без расчёта расписания или наблюдений."""
    result = antenna.visibility({'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': .2},
        {'ecef_m': [6378137., 0., 0.], 'min_elevation_deg': -90.},
        '2025-01-01T00:00:00Z', 0., 1., (0., 0., 0.))
    assert result['visible'] and result['sample_count'] == 2
    assert all(math.isfinite(v) for point in result['az_el_deg'] for v in point)


def test_consuming_engine_versions_include_the_horizon_implementation():
    from mission_planner.app.registry import implementation_manifest
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
    manifests = [implementation_manifest(cls) for cls in (GdsScheduler, AntennaTwin, VisibilityObservationEngine)]
    assert len({m['files']['horizon_mask'] for m in manifests}) == 1
