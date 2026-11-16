"""L2/L3 antennaarray: малые аналитические траектории, без миссии/нагрузки."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from mission_planner.plugins.twin.antenna.antenna_execution import seal_execution
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import initial_drive_state
from mission_planner.physics.antenna.antenna_counters import completed_long_slew_count
from mission_planner.physics.antenna.antenna_counters import count_to_gds
from mission_planner.plugins.scheduler.antenna import antenna_callbacks as callbacks
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.antenna.antenna_state import antenna_state_at
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event

from antenna.test_antenna_state import checked_plan
from antenna.test_antenna_events import outage
from application.test_routine_conditions import rule


class Providers:
    def set_duration_provider(self, callback, *args): self.operation = callback
    def set_transition_provider(self, callback, *args): self.transition = callback


@pytest.mark.parametrize('path,elapsed,expected', [(9.9, 2., 7), (10., 1.99, 7), (10., 2., 8), (10.1, 5., 8)])
def test_count_has_explicit_path_and_completion_boundaries(path, elapsed, expected):
    station = {'long_slew_threshold_deg': 10.}
    assert completed_long_slew_count(station, {'long_slew_count': 7},
        {'angular_path_deg': path, 'acquisition_s': 2.}, elapsed_s=elapsed) == expected


@pytest.mark.parametrize('threshold', [None, 0., -1., float('nan'), float('inf'), True, '10'])
def test_invalid_threshold_rejected_at_initial_boundary(threshold):
    with pytest.raises(PlannerError, match='LONG_SLEW_CONFIGURATION_INVALID'):
        initial_drive_state({'initial_state': {}, 'long_slew_threshold_deg': threshold})


@pytest.mark.parametrize('count', [-1, .5, 2., True, '2', None])
def test_invalid_initial_counter_rejected(count):
    with pytest.raises(PlannerError, match='LONG_SLEW_STATE_INVALID'):
        initial_drive_state({'initial_state': {'long_slew_count': count}, 'long_slew_threshold_deg': 10.})


def test_unconfigured_counter_is_unknown_and_gds_does_not_round():
    assert initial_drive_state({'initial_state': {}})['long_slew_count'] is None
    assert initial_drive_state({'initial_state': {}, 'long_slew_threshold_deg': 10.})['long_slew_count'] == 0
    assert count_to_gds(None) == -1.
    with pytest.raises(PlannerError, match='LONG_SLEW_CONFIGURATION_INVALID'):
        initial_drive_state({'initial_state': {'long_slew_count': 0}})
    with pytest.raises(PlannerError, match='ANTENNA_STATE_PRECISION'):
        count_to_gds(2**53 + 1)


def test_gds_twin_snapshot_and_manual_edit_recalculate_counter(monkeypatch):
    import gds
    plan = checked_plan(monkeypatch, long_slew_threshold_deg=3., long_slew_count=7)
    before = deepcopy(plan.to_dict())
    config = plan.scenario.config
    acquisition = plan.state_trace[0]['movement']['acquisition_s']
    assert antenna_state_at(plan, acquisition - .01)['states']['A']['long_slew_count'] == 7
    assert antenna_state_at(plan, acquisition)['states']['A']['long_slew_count'] == 8
    assert antenna_state_at(plan, 19.)['states']['A']['long_slew_count'] == 8
    execution = AntennaTwin().simulate_nominal(plan)
    assert [r['long_slew_count'] for r in execution.telemetry] == [8, 8, 8]
    assert execution.final_state['idle']['long_slew_count'] == 7
    assert execution.telemetry_units['long_slew_count'] == '1'
    providers = Providers()
    sources = {'fixed': config['sources'][0]}
    callbacks.install_callbacks(providers, plan.scenario, plan.goals.get_items(), sources, config['stations'])
    vector = callbacks.scheduler_state_vector(config['stations'], sources)
    moved = providers.transition(SimpleNamespace(state=vector, after=0, start_seconds=0.))
    assert moved.status == gds.DurationStatus.FEASIBLE
    width = callbacks.GDS_STATE_WIDTH
    assert [moved.end_state[i * width + 7] for i in range(4)] == [8., 8., 8., 7.]
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    scanned = providers.operation(SimpleNamespace(state=moved.end_state, after=0, start_seconds=10.))
    assert scanned.status == gds.DurationStatus.FEASIBLE
    assert [scanned.end_state[i * width + 7] for i in range(4)] == [8., 8., 8., 7.]
    edited = plan.clone()
    for station in edited.scenario.config['stations']:
        station['long_slew_threshold_deg'] = 100.
    checked = check_schedule(edited, dynamics=True)
    assert checked.status == 'FEASIBLE'
    assert all(r['long_slew_count'] == 7 for r in checked.state_trace)
    assert plan.to_dict() == before


@pytest.mark.parametrize('at,expected', [(1, 7), (11, 8)])
def test_event_braking_and_resume_do_not_invent_completed_slew(monkeypatch, at, expected):
    plan = checked_plan(monkeypatch, long_slew_threshold_deg=3., long_slew_count=7)
    draft, _ = prepare_antenna_event(plan, outage(at=at, end=13))
    checkpoint = execution_checkpoint(draft.scenario)
    assert checkpoint['snapshot']['states']['A']['long_slew_count'] == expected
    assert checkpoint['resume_states']['A']['long_slew_count'] == expected
    assert checkpoint['long_slew_thresholds_deg']['A'] == 3.
    # Снимок во время управляемого торможения не прибавляет ещё один slew.
    from mission_planner.plugins.twin.antenna.antenna_state import forecast_state_reader
    state = forecast_state_reader(draft, [])((at + checkpoint['resume_s']) / 2.)['states']['A']
    assert state['long_slew_count'] == expected
    draft.scenario.config['stations'][0]['long_slew_threshold_deg'] = 4.
    with pytest.raises(PlannerError, match='ANTENNA_HISTORY_INVALID'):
        execution_checkpoint(draft.scenario)


def test_missing_checkpoint_count_is_rejected_even_with_valid_digest(monkeypatch):
    plan = checked_plan(monkeypatch, long_slew_threshold_deg=3.)
    draft, _ = prepare_antenna_event(plan, outage())
    checkpoint = draft.scenario.config['antenna_execution']
    del checkpoint['resume_states']['A']['long_slew_count']
    seal_execution(checkpoint)
    with pytest.raises(PlannerError, match='ANTENNA_HISTORY_INVALID'):
        execution_checkpoint(draft.scenario)


def test_count_abort_preserves_state_and_stops_observations(monkeypatch):
    plan = checked_plan(monkeypatch, long_slew_threshold_deg=3., long_slew_count=7)
    plan.goals.get('scan').parameters['routine_abort_conditions'] = [rule('n >= 8',
        fields={'n': 'long_slew_count'}, units={'n': '1'}, state_source='antenna_station', state_selector={"station_id": '*'})]
    result = AntennaTwin().simulate_nominal(check_schedule(plan))
    assert not result.success and result.executed_actions == []
    assert result.feedback.violations[-1].code == 'ROUTINE_ABORT'
    assert result.feedback.violations[-1].time_range == [10., 10.]
    assert result.final_state['A']['long_slew_count'] == 8
    assert result.final_state['A']['az_velocity_deg_s'] == pytest.approx(.1)
    assert result.final_state['idle']['long_slew_count'] == 7


def test_gui_telemetry_exposes_count_and_help_defines_it(monkeypatch):
    from mission_planner.adapters.web.telemetry import telemetry_summary, telemetry_series
    execution = AntennaTwin().simulate_nominal(checked_plan(monkeypatch, long_slew_threshold_deg=3.))
    summary = telemetry_summary(execution)
    field = next(f for f in summary['fields'] if f['field'] == 'long_slew_count')
    assert field['unit'] == '1'
    series = telemetry_series(execution, 'long_slew_count')
    assert series
    from mission_planner.domain.configuration_help import configuration_help
    entries = configuration_help()['entries']
    help_entry = next(e for e in entries if e['path'] == ['config', 'stations', '*', 'long_slew_threshold_deg'])
    assert help_entry['unit'] == 'deg' and help_entry['scenarios'] == ['antennaarray']
