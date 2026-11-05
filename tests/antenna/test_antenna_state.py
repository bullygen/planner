"""Снимки L3 на аналитической геометрии, без GDS solve, реальных станций и L4."""

from copy import deepcopy

import pytest

from mission_planner.domain import Action, EngineProfile, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna import antenna
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.antenna.antenna_state import antenna_state_at
from mission_planner.storage.local_project_store import digest


def checked_plan(monkeypatch, *, cumulative_slew_deg=0., long_slew_threshold_deg=None, long_slew_count=0):
    import mission_planner.plugins.twin.antenna.antennaarray as twin
    monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (4. + .1*t, 1. + .01*t))
    monkeypatch.setattr(twin, 'visibility', lambda *args, **kwargs: {'visible': True, 'elevation_margin_deg': 1.})
    stations = [{'station_id': key, 'initial_state': {'az_deg': 0., 'el_deg': 1., 'cumulative_slew_deg': cumulative_slew_deg},
                 'az_limits_deg': [-180., 540.], 'el_limits_deg': [-5., 89.], 'min_elevation_deg': -5.,
                 'max_az_speed_deg_s': 3., 'max_el_speed_deg_s': 3.,
                 'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1., 'settle_s': 2.}
                for key in ('A', 'B', 'C', 'idle')]
    if long_slew_threshold_deg is not None:
        for station in stations:
            station['long_slew_threshold_deg'] = long_slew_threshold_deg
            station['initial_state']['long_slew_count'] = long_slew_count
    config = {'stations': stations, 'sources': [{'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}], 'minimum_stations_per_science_scan': 3,
              'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}, 'scan_duration_range_s': [1., 30.]}
    scenario = ScenarioSnapshot(frame="ICRF", name='analytic', scenario='antennaarray', epoch_utc='2026-10-09T00:00:00Z',
        horizon_s=20., time_quantum_s=1., config=config, profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='test'))
    goal = ObservationGoal(name='scan', kind='science_scan', target_id='fixed', duration_s=2., resources=['A', 'B', 'C'])
    goals = Goals(name='goals')
    goals.add(goal)
    action = Action(name='scan', goal_id='scan', kind='science_scan', target_id='fixed', resources=goal.resources,
                    start_s=10., duration_s=2.)
    checked = check_schedule(ScheduleCandidate(name='plan', scenario=scenario, goals=goals, actions=[action]), dynamics=True)
    assert checked.status == 'FEASIBLE'
    return checked


def test_snapshot_inside_slew_and_settle_preserves_parent(monkeypatch):
    plan = checked_plan(monkeypatch)
    before = deepcopy(plan.to_dict())
    acquired_s = plan.state_trace[0]['movement']['acquisition_s']
    moving = antenna_state_at(plan, .5)['states']['A']
    assert moving['az_deg'] == pytest.approx(.125)
    assert moving['az_velocity_deg_s'] == pytest.approx(.5)
    assert moving['phase'] == 'slew' and moving['tracking_source_id'] is None
    settling = antenna_state_at(plan, acquired_s + .5)['states']['A']
    assert settling['phase'] == 'settle'
    assert settling['settle_remaining_s'] == pytest.approx(1.5)
    assert settling['az_velocity_deg_s'] == pytest.approx(.1)
    assert settling['az_deg'] == pytest.approx(4. + .1 * (acquired_s + .5))
    assert settling['active_scan_id'] is None
    assert plan.to_dict() == before


@pytest.mark.parametrize('time_s,active', [(10.5, 'scan'), (12., None), (19., None)])
def test_snapshot_tracks_during_and_after_scan_without_velocity_reset(monkeypatch, time_s, active):
    plan = checked_plan(monkeypatch)
    snapshot = antenna_state_at(plan, time_s)
    state = snapshot['states']['A']
    assert state['az_deg'] == pytest.approx(4. + .1*time_s)
    assert state['az_velocity_deg_s'] == pytest.approx(.1)
    assert state['phase'] == 'tracking' and state['active_scan_id'] == active
    assert state['ready_s'] == time_s and snapshot['states_hash'] == digest(snapshot['states'])
    idle = snapshot['states']['idle']
    assert idle['phase'] == 'idle' and idle['az_deg'] == 0. and idle['az_velocity_deg_s'] == 0.


def test_snapshot_rejects_changed_or_old_physical_trace(monkeypatch):
    plan = checked_plan(monkeypatch)
    plan.state_trace[0]['az_deg'] += 1.
    with pytest.raises(PlannerError, match='EVENT_STATE_UNAVAILABLE'):
        antenna_state_at(plan, 10.5)
    plan.diagnostics['antenna_trace_hash'] = digest(plan.state_trace)
    plan.state_trace[0]['drive_model'] = 'rest-boundary-v2'
    plan.diagnostics['antenna_trace_hash'] = digest(plan.state_trace)
    with pytest.raises(PlannerError, match='EVENT_STATE_UNAVAILABLE'):
        antenna_state_at(plan, 10.5)


def test_l2_advances_window_state_with_tracking_velocity(monkeypatch):
    import gds
    from types import SimpleNamespace
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import install_callbacks
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import scheduler_state_vector
    class Providers:
        def set_duration_provider(self, callback, *args): self.operation = callback
        def set_transition_provider(self, callback, *args): self.transition = callback
    plan = checked_plan(monkeypatch)
    sources = {'fixed': plan.scenario.config['sources'][0]}
    dish = plan.scenario.config['stations'][0]
    states = antenna_state_at(plan, 12.)['states']
    provider = Providers()
    install_callbacks(provider, plan.scenario, plan.goals.get_items(), sources, [dish], origin_s=15.)
    vector = scheduler_state_vector([dish], sources, states)
    response = provider.transition(SimpleNamespace(state=vector, after=0, start_seconds=0.))
    assert response.status == gds.DurationStatus.FEASIBLE
    # Источник уже отслеживается: acquisition нулевой, заданное settle остаётся 2 с.
    assert response.seconds == pytest.approx(2., abs=1e-6)
    assert response.end_state[0] == pytest.approx(5.7, abs=1e-6)
    assert response.end_state[2] == pytest.approx(.1, abs=1e-8)


def test_initial_path_survives_l2_l3_and_snapshots_without_charging_new_plan(monkeypatch):
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import GDS_STATE_WIDTH
    from mission_planner.plugins.scheduler.antenna.antenna_callbacks import scheduler_state_vector
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from mission_planner.plugins.outer.antenna.minimum_slew import MinimumSlew
    plan = checked_plan(monkeypatch, cumulative_slew_deg=700.)
    config = plan.scenario.config
    original = deepcopy(config)
    vector = scheduler_state_vector(config['stations'], {'fixed': config['sources'][0]})
    assert [vector[i * GDS_STATE_WIDTH + 6] for i in range(4)] == [700.] * 4
    beginning = antenna_state_at(plan, 0.)['states']
    assert all(s['cumulative_slew_deg'] == 700. for s in beginning.values())
    during = antenna_state_at(plan, .5)['states']
    assert during['A']['cumulative_slew_deg'] > 700. and during['idle']['cumulative_slew_deg'] == 700.
    twin = AntennaTwin().simulate_nominal(plan)
    for row in twin.telemetry:
        assert row['entry_state']['cumulative_slew_deg'] == 700.
        assert row['cumulative_slew_deg'] == pytest.approx(700. + row['slew_path_deg'])
    summary = MinimumSlew().summarize(twin)
    assert summary['metrics']['total_slew_path_deg'] == pytest.approx(sum(r['slew_path_deg'] for r in twin.telemetry))
    assert config == original


@pytest.mark.parametrize('path', [-1., float('nan'), float('inf'), True, '700'])
def test_invalid_initial_path_rejected_before_motion(path):
    from mission_planner.physics.antenna.antenna import initial_drive_state
    with pytest.raises(PlannerError, match='DRIVE_INITIAL_STATE_INVALID'):
        initial_drive_state({'initial_state': {'az_deg': 0., 'el_deg': 0., 'cumulative_slew_deg': path}})
