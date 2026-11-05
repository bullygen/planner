"""Window rejection avoids astrometry; physical and local-origin boundaries remain valid."""

from types import SimpleNamespace

import gds

from mission_planner.domain import ObservationGoal, TimeWindow
from mission_planner.plugins.scheduler.antenna import antenna_callbacks as callbacks


def test_window_prefilter_does_not_call_geometry_outside_and_keeps_edges(monkeypatch):
    class Providers:
        def set_duration_provider(self, callback, *args): self.operation = callback
        def set_transition_provider(self, callback, *args): self.transition = callback
    station = {'station_id': 'A', 'available': True, 'initial_state': {'az_deg': 0., 'el_deg': 45.},
        'az_limits_deg': [-180., 540.], 'el_limits_deg': [0., 90.], 'min_elevation_deg': 0.,
        'max_az_speed_deg_s': 10., 'max_el_speed_deg_s': 10., 'az_acceleration_deg_s2': 1., 'el_acceleration_deg_s2': 1.}
    scenario = SimpleNamespace(config={'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.}}, time_quantum_s=1., epoch_utc='unused')
    goal = ObservationGoal(name='scan', target_id='target', kind='science_scan', duration_s=5., resources=['A'],
                           windows=[TimeWindow(name='allowed', start_s=20., end_s=30.)])
    calls = []
    def visible(*args, **kwargs):
        calls.append((args[3], args[4])); return {'visible': True}
    monkeypatch.setattr(callbacks, 'visibility', visible)
    monkeypatch.setattr(callbacks, 'track_until', lambda *args, **kwargs: {
        'az_deg': 0., 'el_deg': 45., 'az_velocity_deg_s': 0., 'el_velocity_deg_s': 0.})
    providers = Providers()
    callbacks.install_callbacks(providers, scenario, [goal], {'target': {}}, [station], origin_s=10.)
    vector = callbacks.scheduler_state_vector([station], {'target': {}})
    for relative_start in (0., 9., 16., 40.):
        answer = providers.operation(SimpleNamespace(after=0, state=vector, start_seconds=relative_start))
        assert answer.status == gds.DurationStatus.INFEASIBLE
    assert calls == []
    for relative_start in (10., 15.):
        answer = providers.operation(SimpleNamespace(after=0, state=vector, start_seconds=relative_start))
        assert answer.status == gds.DurationStatus.FEASIBLE
    assert calls == [(20., 25.), (25., 30.)]
