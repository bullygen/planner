"""Аналитические случаи движения оси; без GDS, сети станций, ПВЗ и нагрузки."""

import math

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import axis_duration
from mission_planner.physics.antenna.antenna import transition
from mission_planner.physics.antenna.antenna import transition_state
from mission_planner.physics.antenna.antenna_motion import axis_motion
from mission_planner.physics.antenna.antenna_motion import braking_motion
from mission_planner.physics.antenna.antenna_motion import require_axis_limits


@pytest.mark.parametrize('distance', [0., 1., -1., 4., -4., 20., -20.])
def test_rest_profile_reproduces_duration_and_respects_limits(distance):
    motion = axis_motion(3., 0., 3. + distance, 0., 2., 1.)
    assert motion.duration_s == pytest.approx(axis_duration(distance, 2., 1.))
    state = motion.state(motion.duration_s)
    assert state['position_deg'] == pytest.approx(3. + distance)
    assert state['velocity_deg_s'] == pytest.approx(0.)
    assert state['path_deg'] == pytest.approx(abs(distance))
    # Несколько точек аналитического примера, не нагрузочный временной прогон.
    for fraction in (0., .25, .5, .75, 1.):
        state = motion.state(fraction * motion.duration_s)
        assert abs(state['velocity_deg_s']) <= 2. + 1e-12
        assert abs(state['acceleration_deg_s2']) <= 1.


def test_acceleration_cruise_braking_states_are_actual_positions_not_endpoints():
    motion = axis_motion(0., 0., 20., 0., 2., 1.)
    assert motion.duration_s == 12.
    assert motion.state(1.) == {'position_deg': .5, 'velocity_deg_s': 1., 'acceleration_deg_s2': 1., 'path_deg': .5}
    assert motion.state(3.) == {'position_deg': 4., 'velocity_deg_s': 2., 'acceleration_deg_s2': 0., 'path_deg': 4.}
    assert motion.state(11.) == {'position_deg': 19.5, 'velocity_deg_s': 1., 'acceleration_deg_s2': -1., 'path_deg': 19.5}


@pytest.mark.parametrize('q0,v0,q1,v1', [(0., -1., 6., 1.), (0., 2., .5, 0.), (0., 0., 6., -1.),
                                       (0., -2., -.5, 0.), (0., 2., 0., 0.)])
def test_nonzero_velocity_boundaries_and_reversal(q0, v0, q1, v1):
    motion = axis_motion(q0, v0, q1, v1, 3., 1.)
    assert motion.state(0.)['velocity_deg_s'] == v0
    end = motion.state(motion.duration_s)
    assert end['position_deg'] == pytest.approx(q1, abs=1e-12)
    assert end['velocity_deg_s'] == pytest.approx(v1, abs=1e-12)
    assert end['path_deg'] >= abs(q1 - q0) - 1e-12
    if q1 == .5:
        # Из v=2 при A=1 нельзя остановиться раньше q=2, затем нужен возврат.
        assert motion.position_bounds()[1] == pytest.approx(2.)
        assert end['path_deg'] == pytest.approx(3.5)
        assert motion.duration_s == pytest.approx(2. + 2 * math.sqrt(1.5))


def test_interrupted_movement_can_continue_without_position_or_velocity_jump():
    first = axis_motion(0., 0., 20., 0., 2., 1.)
    at_event = first.state(3.)
    after = axis_motion(at_event['position_deg'], at_event['velocity_deg_s'], 12., 0., 2., 1.)
    assert after.state(0.)['position_deg'] == at_event['position_deg']
    assert after.state(0.)['velocity_deg_s'] == at_event['velocity_deg_s']
    assert after.state(after.duration_s)['position_deg'] == pytest.approx(12.)


def test_changed_speed_cap_does_not_clip_initial_velocity_and_braking_checks_full_path():
    with pytest.raises(PlannerError, match='DRIVE_SPEED_EXCEEDED'):
        axis_motion(10., 2., 11., 0., 1., 1.)
    stopped = braking_motion(10., 2., 1.)
    assert stopped.duration_s == 2.
    assert stopped.state(2.)['position_deg'] == 12.
    assert stopped.state(2.)['velocity_deg_s'] == 0.
    with pytest.raises(PlannerError, match='DRIVE_PATH_LIMIT'):
        require_axis_limits(stopped, [0., 11.])
    require_axis_limits(stopped, [0., 12.])
    # Допустимые endpoints сами по себе недостаточны при перелёте/возврате.
    returning = axis_motion(0., 2., .5, 0., 3., 1.)
    with pytest.raises(PlannerError, match='DRIVE_PATH_LIMIT'):
        require_axis_limits(returning, [-1., 1.])


def test_two_axes_and_settle_use_common_clock(monkeypatch):
    import mission_planner.physics.antenna.antenna as antenna
    monkeypatch.setattr(antenna, 'az_el', lambda *args: (20., 1.))
    station = {'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 90.],
               'max_az_speed_deg_s': 2., 'max_el_speed_deg_s': 2.,
               'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 3.}
    movement = transition(station, {'az_deg': 0., 'el_deg': 0.}, {}, 'unused', 0., ())
    assert movement['duration_s'] == pytest.approx(15.)
    assert transition_state(movement, 1.)['az_deg'] == .5
    assert 0. < transition_state(movement, 3.)['el_deg'] < 1.
    assert transition_state(movement, 3.)['el_velocity_deg_s'] > 0.
    assert transition_state(movement, 13.)['phase'] == 'settle'
    final = transition_state(movement, movement['duration_s'])
    assert final['phase'] == 'ready' and final['cumulative_slew_deg'] == pytest.approx(21.)
    with pytest.raises(PlannerError, match='MOTION_TIME_RANGE'):
        transition_state(movement, 16.)


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -1.])
def test_invalid_parameters_do_not_produce_trajectory(value):
    with pytest.raises(PlannerError, match='DRIVE_PARAMETERS_INVALID'):
        axis_motion(0., 0., 1., 0., value, 1.)


def test_l2_callback_preserves_velocity_from_gds_state(monkeypatch):
    """Вызов public DurationResult/provider; solve GDS и геометрия не запускаются."""
    from types import SimpleNamespace
    import gds
    import mission_planner.physics.antenna.antenna as antenna
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import install_callbacks
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import scheduler_state_vector
    class Providers:
        def set_duration_provider(self, callback, *args): self.operation = callback
        def set_transition_provider(self, callback, *args): self.transition = callback
    monkeypatch.setattr(antenna, 'az_el', lambda *args: (.5, 0.))
    station = {'station_id': 'A', 'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 90.],
               'max_az_speed_deg_s': 3., 'max_el_speed_deg_s': 3.,
               'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 0.,
               'initial_state': {'az_deg': 0., 'el_deg': 0., 'az_velocity_deg_s': 2.}}
    problem = Providers()
    scenario = SimpleNamespace(config={'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}},
                               time_quantum_s=1., epoch_utc='unused')
    goal = SimpleNamespace(duration_s=1., target_id='fixed', resources=['A'])
    install_callbacks(problem, scenario, [goal], {'fixed': {}}, [station])
    state = scheduler_state_vector([station], {'fixed': {}})
    response = problem.transition(SimpleNamespace(after=0, state=state, start_seconds=0.))
    assert response.status == gds.DurationStatus.FEASIBLE
    assert response.seconds == pytest.approx(2. + 2 * math.sqrt(1.5))
    assert list(response.end_state[:4]) == pytest.approx([.5, 0., 0., 0.])
    assert response.end_state[4] == response.seconds and response.end_state[5] == 0.


def test_intercept_time_matches_analytic_uniformly_moving_target(monkeypatch):
    import mission_planner.physics.antenna.antenna as antenna
    monkeypatch.setattr(antenna, 'az_el', lambda source, station, epoch, t, eop: (4. + .1 * t, 0.))
    station = {'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 90.],
               'max_az_speed_deg_s': 10., 'max_el_speed_deg_s': 10.,
               'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 0.}
    movement = transition(station, {'az_deg': 0., 'el_deg': 0.}, {}, 'unused', 0., ())
    # q1=4+0.1T, v1=0.1; p²=q1+v1²/2 и T=2p-v1.
    expected = .1 + math.sqrt(16.02)
    assert movement['duration_s'] == pytest.approx(expected, abs=1e-6)
    assert movement['az_deg'] == pytest.approx(4. + .1 * expected, abs=1e-6)
    assert movement['az_velocity_deg_s'] == pytest.approx(.1, abs=1e-10)


def test_l3_rejects_start_that_requires_ignoring_initial_velocity(monkeypatch):
    """Один искусственный scan с постоянной координатой; никаких ephemeris/EOP solve."""
    from types import SimpleNamespace
    import mission_planner.physics.antenna.antenna as antenna
    from mission_planner.plugins.twin.antenna.antennaarray import antenna_trace
    monkeypatch.setattr(antenna, 'az_el', lambda *args: (.5, 0.))
    stations = [{'station_id': name, 'initial_state': {'az_deg': 0., 'el_deg': 0., 'az_velocity_deg_s': 2.},
                 'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 90.],
                 'max_az_speed_deg_s': 3., 'max_el_speed_deg_s': 3.,
                 'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 0.}
                for name in ('A', 'B', 'C')]
    config = {'sources': [{'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}], 'stations': stations,
              'minimum_stations_per_science_scan': 3, 'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}}
    scenario = SimpleNamespace(config=config, epoch_utc='unused', time_quantum_s=1.)
    action = SimpleNamespace(name='one', kind='science_scan', target_id='fixed', resources=['A', 'B', 'C'],
                             start_s=2., get_end_s=lambda: 3.)
    errors, trace, states, executed = antenna_trace(SimpleNamespace(scenario=scenario, actions=[action]))
    assert len(errors) == 3 and {error.code for error in errors} == {'SLEW_TOO_LONG'}
    assert trace == [] and executed == []
    assert all(state['az_velocity_deg_s'] == 2. for state in states.values())
