"""Снимки L3 на аналитической геометрии, без GDS solve, реальных станций и L4."""

from planner.domain import Action, EngineProfile, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate
from planner.physics.antenna import antenna
from planner.plugins.scheduler.checker import check_schedule


def checked_plan(monkeypatch, *, cumulative_slew_deg=0., long_slew_threshold_deg=None, long_slew_count=0):
    import planner.plugins.twin.antenna.antennaarray as twin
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

__test__ = False
