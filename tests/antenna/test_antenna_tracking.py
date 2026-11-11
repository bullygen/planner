"""Короткие аналитические профили и callbacks, без реальной сети/GDS solve/L4."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna import antenna
from mission_planner.physics.antenna.antenna_motion import axis_motion
from mission_planner.physics.antenna.antenna_motion import axis_motion_at_duration


def station(name='A'):
    return {'station_id': name, 'initial_state': {'az_deg': 0., 'el_deg': 1.},
            'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 89.], 'min_elevation_deg': -5.,
            'max_az_speed_deg_s': 3., 'max_el_speed_deg_s': 3.,
            'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 0.}


@pytest.mark.parametrize('q0,v0,q1,v1', [(0., 0., 3., .1), (0., 2., .5, 0.),
                                       (0., -1., -5., 1.), (1., 0., 1., 0.), (0., 1., 2., 1.)])
def test_synchronized_axis_reaches_both_boundary_conditions(q0, v0, q1, v1):
    minimum = axis_motion(q0, v0, q1, v1, 3., 1.)
    for extra in (0., .5, 5.):
        duration = minimum.duration_s + extra
        motion = axis_motion_at_duration(q0, v0, q1, v1, 3., 1., duration)
        end = motion.state(motion.duration_s)
        assert motion.duration_s == pytest.approx(duration, abs=1e-12)
        assert end['position_deg'] == pytest.approx(q1, abs=1e-12)
        assert end['velocity_deg_s'] == pytest.approx(v1, abs=1e-12)
        for fraction in (0., .25, .5, .75, 1.):
            sample = motion.state(fraction * motion.duration_s)
            assert abs(sample['velocity_deg_s']) <= 3. + 1e-12
            assert abs(sample['acceleration_deg_s2']) <= 1.


def test_synchronization_refuses_too_short_duration():
    with pytest.raises(PlannerError, match='DRIVE_DURATION_INFEASIBLE'):
        axis_motion_at_duration(0., 0., 10., 0., 3., 1., 1.)
    # Совпадение q/v при T=0 не означает достижимости в произвольное T>0:
    # с v0=v1=1 для возврата к q0 нужен полный разворот, минимум 4 секунды.
    with pytest.raises(PlannerError, match='DRIVE_DURATION_INFEASIBLE'):
        axis_motion_at_duration(0., 1., 0., 1., 3., 1., .5)
    returned = axis_motion_at_duration(0., 1., 0., 1., 3., 1., 4.)
    assert returned.state(returned.duration_s)['position_deg'] == pytest.approx(0.)


def test_acquisition_converges_from_both_sides_for_rotating_earth_source():
    """Регрессия цикла около допуска: реальная ERFA-геометрия, не заглушка движения."""
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    from mission_planner.physics.antenna.antenna_motion import AxisMotion
    scene = demo_intent(scan_count=1).scenario
    dish = scene.config['stations'][0]
    dish['initial_state']['az_deg'] = -120.
    dish['max_az_speed_deg_s'] = 3.
    movement = antenna.transition(dish, antenna.initial_drive_state(dish),
        scene.config['sources'][0], scene.epoch_utc, 0., (0., 0., 0.))
    duration = movement['acquisition_s']
    assert 9.95 < duration < 9.96
    target = antenna.tracking_state(dish, scene.config['sources'][0], scene.epoch_utc,
        duration, (0., 0., 0.), reference_az_deg=-120.)
    for axis in ('az', 'el'):
        record = movement['axis_motion'][axis]
        motion = AxisMotion(record['position_deg'], record['velocity_deg_s'], record['phases'])
        final = motion.state(motion.duration_s)
        assert motion.duration_s == pytest.approx(duration, abs=1e-12)
        assert final['position_deg'] == pytest.approx(target[axis+'_deg'], abs=1e-10)
        assert final['velocity_deg_s'] == pytest.approx(target[axis+'_velocity_deg_s'], abs=1e-10)


class FiniteDirection:
    """Аналитическая проверка приводов на конечном интервале, не орбитальный прогноз."""
    interval_s=(0.,10.)
    identity='analytic-test'

    def __call__(self,time_s):
        assert 0. <= time_s <= 10., 'Interpolation must not request unknown past/future'
        return 4.+.1*time_s+.001*time_s**2, 1.+.01*time_s


@pytest.mark.parametrize('time,stencil',[(0.,'forward'),(.1,'forward'),(5.,'central'),(10.,'backward')])
def test_finite_direction_has_one_sided_derivatives_at_coverage_edges(time,stencil):
    result=antenna.tracking_state(station(),{},'unused',time,(),direction_at=FiniteDirection())
    assert result['derivative_stencil']==stencil
    assert result['az_velocity_deg_s']==pytest.approx(.1+.002*time,abs=1e-10)
    assert result['az_acceleration_deg_s2']==pytest.approx(.002,abs=1e-10)
    assert result['el_velocity_deg_s']==pytest.approx(.01,abs=1e-10)


def test_dynamic_transition_keeps_serializable_evidence_and_requires_same_direction():
    import json
    direction=FiniteDirection()
    dish=station()
    movement=antenna.transition(dish,dish['initial_state'],{},'unused',0.,(),direction_at=direction)
    json.dumps(movement,allow_nan=False)
    with pytest.raises(PlannerError,match='TRACKING_DIRECTION_REQUIRED'):
        antenna.transition_state(movement,movement['duration_s'])
    end=antenna.transition_state(movement,movement['duration_s'],direction_at=direction)
    assert end['az_deg']==pytest.approx(direction(movement['duration_s'])[0])
    with pytest.raises(PlannerError,match='VISIBILITY_NUMERICS_INVALID'):
        antenna.visibility({},dish,'unused',3.,4.,(),direction_at=direction)
    dish['visibility_numerics']={'angular_speed_bound_rad_s':1e-5}
    with pytest.raises(PlannerError,match='VISIBILITY_BOUND_EXCEEDED'):
        antenna.visibility({},dish,'unused',3.,4.,(),direction_at=direction,step_s=.5)


def test_tracking_derivatives_match_polynomial_and_cross_zero_azimuth(monkeypatch):
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: ((359. + .2 * t + .01 * t*t) % 360, 1. + .1*t))
    sample = antenna.tracking_state(station(), {}, 'unused', 5., (), reference_az_deg=359.)
    assert sample['az_deg'] == pytest.approx(360.25)
    assert sample['az_velocity_deg_s'] == pytest.approx(.3, abs=1e-10)
    assert sample['az_acceleration_deg_s2'] == pytest.approx(.02, abs=1e-10)
    assert sample['el_velocity_deg_s'] == pytest.approx(.1, abs=1e-10)
    assert sample['el_acceleration_deg_s2'] == pytest.approx(0., abs=1e-10)


def test_tracking_does_not_switch_cable_wrap_branch(monkeypatch):
    dish = station()
    dish['az_limits_deg'] = [0., 360.]
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: ((359. + .2*t) % 360, 1.))
    with pytest.raises(PlannerError, match='DRIVE_PATH_LIMIT'):
        antenna.track_until(dish, {}, 'unused', 0., 10., (), reference_az_deg=359.)


def test_tracking_limits_and_unconfirmed_derivative_are_explicit(monkeypatch):
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (4.*t, 1.))
    with pytest.raises(PlannerError, match='TRACKING_DRIVE_LIMIT'):
        antenna.tracking_state(station(), {}, 'unused', 0., ())
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (.01*t**5, 1.))
    with pytest.raises(PlannerError, match='TRACKING_DERIVATIVE_UNCONFIRMED'):
        antenna.tracking_state(station(), {}, 'unused', 0., ())


def test_acquisition_and_settle_keep_nonzero_velocity_continuous(monkeypatch):
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (4. + .1*t, 1. + .01*t))
    dish = station()
    dish['settle_s'] = 2.
    movement = antenna.transition(dish, dish['initial_state'], {}, 'unused', 0., ())
    acquired = antenna.transition_state(movement, movement['acquisition_s'])
    before = antenna.transition_state(movement, movement['acquisition_s'] - 1e-7)
    after = antenna.transition_state(movement, movement['acquisition_s'] + 1e-7)
    for axis, velocity in (('az', .1), ('el', .01)):
        assert before[axis + '_velocity_deg_s'] == pytest.approx(velocity, abs=2e-7)
        assert acquired[axis + '_velocity_deg_s'] == pytest.approx(velocity, abs=1e-10)
        assert after[axis + '_velocity_deg_s'] == pytest.approx(velocity, abs=1e-10)
        assert abs(after[axis + '_deg'] - before[axis + '_deg']) < 3e-8
    final = antenna.transition_state(movement, movement['duration_s'])
    assert final['az_deg'] == pytest.approx(4. + .1 * movement['duration_s'])
    assert final['az_velocity_deg_s'] == pytest.approx(.1)


def test_outage_is_half_open_and_does_not_disable_motion(monkeypatch):
    import gds
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import install_callbacks
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import scheduler_state_vector
    class Providers:
        def set_duration_provider(self, callback, *args): self.operation = callback
        def set_transition_provider(self, callback, *args): self.transition = callback
    monkeypatch.setattr(antenna, 'az_el', lambda *args: (1., 1.))
    dish = station()
    dish['observation_unavailable'] = [[0., 10.]]
    assert antenna.available(dish, 0., 10.)
    assert not antenna.observing_available(dish, 9., 11.)
    assert antenna.observing_available(dish, 10., 11.)
    sources = {'fixed': {'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}}
    config = {'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}}
    scenario = SimpleNamespace(config=config, time_quantum_s=1., epoch_utc='unused')
    goal = SimpleNamespace(duration_s=1., target_id='fixed', resources=['A'])
    problem = Providers()
    install_callbacks(problem, scenario, [goal], sources, [dish])
    state = scheduler_state_vector([dish], sources)
    movement = problem.transition(SimpleNamespace(after=0, state=state, start_seconds=0.))
    assert movement.status == gds.DurationStatus.FEASIBLE
    # Подменяется только видимость; обработка недоступности использует код callback.
    import mission_planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    refused = problem.operation(SimpleNamespace(after=0, state=movement.end_state, start_seconds=9.))
    accepted = problem.operation(SimpleNamespace(after=0, state=movement.end_state, start_seconds=10.))
    assert refused.status == gds.DurationStatus.INFEASIBLE
    assert accepted.status == gds.DurationStatus.FEASIBLE


@pytest.mark.parametrize('owner', ['station', 'source'])
def test_l3_observation_outage_blocks_scan_only(monkeypatch, owner):
    from mission_planner.domain import Action
    from mission_planner.plugins.twin.antenna.antennaarray import antenna_trace
    import mission_planner.plugins.twin.antenna.antennaarray as twin
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (1. + .01*t, 1.))
    monkeypatch.setattr(twin, 'visibility', lambda *args, **kwargs: {'visible': True, 'elevation_margin_deg': 1.})
    stations = [station(name) for name in ('A', 'B', 'C')]
    sources = [{'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}]
    record = stations[0] if owner == 'station' else sources[0]
    record['observation_unavailable'] = [[0., 10.]]
    config = {'stations': stations, 'sources': sources, 'minimum_stations_per_science_scan': 3,
              'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}}
    scenario = SimpleNamespace(config=config, epoch_utc='unused', time_quantum_s=1.)
    action = Action(name='scan', goal_id='scan', kind='science_scan', target_id='fixed',
                    resources=['A', 'B', 'C'], start_s=10., duration_s=1.)
    before = deepcopy(config)
    errors, trace, states, executed = antenna_trace(SimpleNamespace(scenario=scenario, actions=[action]))
    assert not errors and len(executed) == 1 and config == before
    assert all(state['az_velocity_deg_s'] == pytest.approx(.01) for state in states.values())
    assert all(state['tracking_source_id'] == 'fixed' for state in states.values())
    action.start_s = 9.
    errors, _, _, executed = antenna_trace(SimpleNamespace(scenario=scenario, actions=[action]))
    assert errors and not executed
