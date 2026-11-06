"""События на линейной искусственной геометрии, без реальных станций и ПВЗ."""

from copy import deepcopy

import pytest

from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.twin.antenna.antenna_state import antenna_state_at
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.scenarios.antenna.antenna_events import prepare_antenna_event
from mission_planner.scenarios.antenna.antenna_events import repair_antenna_event

from antenna.test_antenna_state import checked_plan


def outage(at=11, end=13, **extra):
    return {'type': 'station_outage', 'station_ids': ['A'],
            'at_utc': f'2026-10-09T00:00:{at:02d}Z', 'end_utc': f'2026-10-09T00:00:{end:02d}Z', **extra}


def test_event_during_scan_keeps_parent_and_retains_unassessed_exposure(monkeypatch):
    parent = checked_plan(monkeypatch)
    original = deepcopy(parent.to_dict())
    draft, receipt = prepare_antenna_event(parent, outage())
    checkpoint = execution_checkpoint(draft.scenario)
    assert parent.to_dict() == original and draft.status == 'DRAFT' and draft.checked_hash is None
    assert draft.actions == [] and [g.name for g in draft.goals.get_items()] == ['scan']
    assert receipt['at_s'] == 11. and receipt['resume_s'] == pytest.approx(11.1)
    assert checkpoint['snapshot']['states']['A']['az_velocity_deg_s'] == pytest.approx(.1)
    assert checkpoint['resume_states']['A']['az_deg'] == pytest.approx(5.105)
    assert checkpoint['resume_states']['A']['az_velocity_deg_s'] == 0.
    interrupted = checkpoint['history']['interrupted_scans'][0]
    assert interrupted['action'] == original['actions'][0] and interrupted['elapsed_s'] == 1.
    assert interrupted['science_status'] == 'not_assessed' and completed_history_actions(draft.scenario) == []
    dish = draft.scenario.config['stations'][0]
    assert dish['observation_unavailable'] == [[11., 13.]] and dish.get('available', True)


def test_completed_scan_moves_to_history_and_l4_still_sees_it(monkeypatch):
    from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    parent = checked_plan(monkeypatch)
    draft, _ = prepare_antenna_event(parent, outage(at=15, end=18))
    assert len(completed_history_actions(draft.scenario)) == 1 and not draft.actions and not draft.goals.get_items()
    checked = check_schedule(draft, dynamics=True)
    assert checked.status == 'FEASIBLE'
    execution = AntennaTwin().simulate_nominal(checked)
    assert [a.to_dict() for a in execution.executed_actions] == [a.to_dict() for a in parent.actions]
    assert execution.telemetry == parent.state_trace
    assert EopObservationEngine().exposure_actions(checked) == ['scan']


def test_lower_speed_limit_records_transient_and_integrates_braking(monkeypatch):
    parent = checked_plan(monkeypatch)
    event = {'type': 'slew_performance_change', 'at_utc': '2026-10-09T00:00:11Z',
             'station_id': 'A', 'max_az_speed_deg_s': .05, 'az_acceleration_deg_s2': .5}
    draft, receipt = prepare_antenna_event(parent, event)
    checkpoint = execution_checkpoint(draft.scenario)
    assert receipt['resume_s'] == pytest.approx(11.2)
    assert checkpoint['stop_profiles']['A']['initial_above_new_speed_limit'] == ['az']
    assert checkpoint['resume_states']['A']['az_deg'] == pytest.approx(5.11)
    assert parent.scenario.config['stations'][0]['max_az_speed_deg_s'] == 3.


def test_source_disable_is_future_interval_and_checksum_rejects_mutation(monkeypatch):
    parent = checked_plan(monkeypatch)
    draft, _ = prepare_antenna_event(parent, {'type': 'source_disable', 'source_ids': ['fixed'],
        'at_utc': '2026-10-09T00:00:11Z', 'end_utc': '2026-10-09T00:00:16Z'})
    assert draft.scenario.config['sources'][0]['observation_unavailable'] == [[11., 16.]]
    assert parent.scenario.config['sources'] == [{'source_id': 'fixed', 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.}]
    draft.scenario.config['antenna_execution']['resume_states']['A']['az_deg'] += 1.
    with pytest.raises(PlannerError, match='ANTENNA_HISTORY_MODIFIED'):
        check_schedule(draft, dynamics=True)


def test_tiny_gds_repairs_from_stopped_state_and_allows_next_event_during_braking(monkeypatch):
    """Одна цель, 8 временных слотов, линейная геометрия; реальные ephemeris не вызываются."""
    from mission_planner.physics.antenna import antenna
    import mission_planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    parent = checked_plan(monkeypatch, long_slew_threshold_deg=3., long_slew_count=7)
    parent.scenario.config['sources'][0].update(ra_rad=0., dec_rad=0.)
    parent.scenario.config['gds'] = {'iterations': 30, 'restarts': 1, 'repair_steps': 20, 'seed': 42}
    # Обновлённые входные данные получают новую проверку, без подмены checked hash.
    parent = check_schedule(parent, dynamics=True)
    draft, receipt = prepare_antenna_event(parent, outage())
    repaired = repair_antenna_event(draft, receipt, GdsScheduler(), window_s=[12., 20.])
    assert repaired.status == 'FEASIBLE', [v.to_dict() for v in repaired.violations]
    assert repaired.actions[0].start_s >= 13. and repaired.scenario.epoch_utc == parent.scenario.epoch_utc
    assert repaired.scenario.config['antenna_execution'] == draft.scenario.config['antenna_execution']
    assert repaired.diagnostics['antenna_event']['outcome'] == 'repaired'
    assert all(row['long_slew_count'] == 8 for row in repaired.state_trace)
    during = antenna_state_at(repaired, 11.05)['states']['A']
    assert during['phase'] == 'braking' and during['az_velocity_deg_s'] == pytest.approx(.05)
    assert during['long_slew_count'] == 8
    second, _ = prepare_antenna_event(repaired, {'type': 'source_disable', 'source_ids': ['fixed'],
        'at_utc': '2026-10-09T00:00:11.05Z', 'end_utc': '2026-10-09T00:00:13Z'})
    assert len(second.scenario.config['antenna_execution']['history']['events']) == 2
    assert second.scenario.config['antenna_execution']['snapshot']['states']['A']['az_velocity_deg_s'] == pytest.approx(.05)
    assert second.scenario.config['antenna_execution']['resume_states']['A']['long_slew_count'] == 8


def test_event_repair_does_not_start_before_physical_stop(monkeypatch):
    parent = checked_plan(monkeypatch)
    draft, receipt = prepare_antenna_event(parent, outage())
    with pytest.raises(PlannerError, match='ANTENNA_EVENT_WINDOW_INVALID'):
        repair_antenna_event(draft, receipt, GdsScheduler(), window_s=[11., 20.])
    with pytest.raises(PlannerError, match='ANTENNA_EVENT_LOCK_POLICY_INVALID'):
        prepare_antenna_event(parent, outage(), release_future_locks='false')


def test_event_history_plot_distinguishes_interrupted_exposure(monkeypatch):
    from matplotlib.axes import Axes
    from mission_planner.adapters.web.plots import render_plot
    captured = []
    original_legend = Axes.legend
    def legend(axis, *args, **kwargs):
        captured.extend(handle.get_label() for handle in kwargs.get('handles', []))
        return original_legend(axis, *args, **kwargs)
    monkeypatch.setattr(Axes, 'legend', legend)
    draft, _ = prepare_antenna_event(checked_plan(monkeypatch), outage())
    assert render_plot(draft, 'schedule').startswith(b'\x89PNG')
    assert 'Прерванные: качество не оценено' in captured and 'Управляемое торможение' in captured


def test_public_operation_serialization_and_worker_registration(monkeypatch, tmp_path):
    from mission_planner.app.job_manager import JobManager
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import ScheduleCandidate
    from mission_planner.storage.local_project_store import ProjectStore
    import mission_planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    parent = checked_plan(monkeypatch)
    parent.scenario.config['sources'][0].update(ra_rad=0., dec_rad=0.)
    parent.scenario.config['gds'] = {'iterations': 30, 'restarts': 1, 'repair_steps': 20, 'seed': 42}
    parent = check_schedule(parent, dynamics=True)
    store = ProjectStore(tmp_path)
    project = store.create('event-project')
    project.add_item(parent)
    planner = MissionPlanner(project, artifact_store=store, payload_threshold_bytes=1)
    result = planner.run_task(parent, event=outage(), task='apply_antenna_event')
    assert result.status == 'FEASIBLE' and 'run_task' in JobManager.HEAVY_OPERATIONS
    assert 'apply_antenna_event' in planner.registry.describe_tasks()
    assert planner.materialize(project.get_item(parent.name)).to_dict() == parent.to_dict()
    reopened = ScheduleCandidate.from_dict(result.to_dict())
    assert execution_checkpoint(reopened.scenario) == execution_checkpoint(result.scenario)
    assert execution_checkpoint(reopened.scenario)['history'] == {}
    assert antenna_state_at(planner.materialize(reopened), 11.05)['states']['A']['phase'] == 'braking'


def test_graph_encodes_recovery_state_and_time_without_training(monkeypatch):
    from mission_planner.domain import ExperimentIntent
    from mission_planner.plugins.training.graph import NODE_FEATURES, STATE_FEATURES, build_graph, prefix_state
    parent = checked_plan(monkeypatch)
    parent.scenario.config['sources'][0].update(ra_rad=0., dec_rad=0.)
    parent = check_schedule(parent, dynamics=True)
    draft, receipt = prepare_antenna_event(parent, outage())
    intent = ExperimentIntent(name='future', scenario=draft.scenario, goals=draft.goals)
    graph = build_graph(intent)
    assert graph['schema'] == 'planning-graph-1.2'
    row = graph['node_features'][graph['node_types'].index('antennaarray:resource')]
    assert row[NODE_FEATURES.index('resource_initial_az_deg')] == pytest.approx(5.105)
    assert row[NODE_FEATURES.index('resource_state_time_s')] == pytest.approx(receipt['resume_s'])
    assert prefix_state(intent, [])[2 * STATE_FEATURES.index('elapsed_s')] == pytest.approx(receipt['resume_s'])


def test_history_blob_keeps_checked_identity_and_reopens_without_inline_history(monkeypatch, tmp_path):
    """Несколько записей с порогом 1 byte проверяют память-контракт без нагрузки."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain.plans import require_checked, schedule_hash
    from mission_planner.storage.local_project_store import ProjectStore
    from mission_planner.storage.payloads import externalize, hydrate
    parent = checked_plan(monkeypatch)
    draft, _ = prepare_antenna_event(parent, outage(at=15, end=18))
    checked = check_schedule(draft, dynamics=True)
    original = deepcopy(checked.to_dict())
    store = ProjectStore(tmp_path)
    project = store.create('history')
    light = externalize(checked, store, 'history', threshold_bytes=1)
    checkpoint = execution_checkpoint(light.scenario)
    assert checkpoint['history'] == {} and checkpoint['history_summary']['completed_actions'] == 1
    assert schedule_hash(light) == checked.checked_hash
    require_checked(light)
    # L2 и состояние checkpoint доступны без чтения истории. L4 явно требует blob.
    assert antenna_state_at(light, 16.)['states']['A']['az_velocity_deg_s'] == 0.
    with pytest.raises(PlannerError, match='ANTENNA_HISTORY_NOT_MATERIALIZED'):
        completed_history_actions(light.scenario)
    assert checked.to_dict() == original
    assert externalize(checked, store, 'history', threshold_bytes=100000).to_dict() == original
    project.add_item(light)
    store.save('history', project)
    reopened = store.open('history')
    restored = hydrate(reopened.get_item(light.name), store, 'history')
    assert restored.to_dict() == original
    execution = MissionPlanner(reopened, artifact_store=store).simulate(reopened.get_item(light.name))
    materialized = MissionPlanner(reopened, artifact_store=store).materialize(execution)
    assert len(materialized.executed_actions) == 1
    assert store.verify('history')['ok']
    restored.scenario.config['antenna_execution']['history']['events'][0]['at_s'] += 1
    with pytest.raises(PlannerError, match='PLAN_RECHECK_REQUIRED'):
        require_checked(restored)
    with pytest.raises(PlannerError, match='ANTENNA_HISTORY_MODIFIED'):
        execution_checkpoint(restored.scenario)


def test_local_pareto_uses_modified_future_and_l4_routing(monkeypatch, tmp_path):
    """Проверка композиции: L1/L4 doubles, реальный малый GDS и аналитический L3."""
    from types import SimpleNamespace
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject, ScienceEvaluation, SyntheticDataset
    from mission_planner.domain.plans import schedule_hash
    from mission_planner.scenarios.antenna.antenna_tasks import ApplyAntennaEvent
    from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
    import mission_planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    parent = checked_plan(monkeypatch)
    parent.scenario.config['sources'] = [{'source_id': key, 'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': 0.} for key in ('fixed', 'alternate')]
    parent.scenario.config['gds'] = {'iterations': 30, 'restarts': 1, 'repair_steps': 20, 'seed': 42}
    parent.scenario.config['objectives'] = [
        {'name': 'fixture_a', 'source': 'science', 'metric': 'fixture_a', 'direction': 'min', 'unit': '1'},
        {'name': 'fixture_b', 'source': 'science', 'metric': 'fixture_b', 'direction': 'max', 'unit': '1'}]
    parent = check_schedule(parent, dynamics=True)
    draft, receipt = prepare_antenna_event(parent, outage())
    receipt.update(window_s=[12., 20.], goal_ids=['scan'])
    planner = MissionPlanner(MissionProject(name='pareto-fixture'), run_directory=tmp_path)
    operation = ApplyAntennaEvent(planner)
    checkpoint_hash = execution_checkpoint(draft.scenario)['sha256']
    seen = []
    def synthesize(execution, seed):
        seen.append([a.target_id for a in execution.executed_actions])
        return SyntheticDataset(name='routing-data', scenario=execution.schedule.scenario,
                                schedule_hash=schedule_hash(execution.schedule), fidelity='test-double')
    monkeypatch.setattr(planner, 'synthesize', synthesize)
    monkeypatch.setattr(planner, 'infer', lambda data: ScienceEvaluation(name='routing-science',
                       metrics={'fixture_a': 1., 'fixture_b': 2.}, metric_units={'fixture_a': '1', 'fixture_b': '1'}, fidelity='test-double'))
    def optimize(intent, variables, evaluate, directory, **kwargs):
        assert kwargs['mode'] == 'pareto'
        candidate = DecisionCodec(intent, variables).decode([1.])
        value = evaluate(candidate)
        assert value.feasible and value.objectives == {'fixture_a': 1., 'fixture_b': 2.}
        assert value.schedule.actions[0].target_id == 'alternate'
        assert execution_checkpoint(value.schedule.scenario)['sha256'] == checkpoint_hash
        return {'evaluations': [value.name]}
    engine = operation.engine
    monkeypatch.setattr(operation, 'engine', lambda kind, scenario: SimpleNamespace(optimize=optimize) if kind == 'outer' else engine(kind, scenario))
    result = operation._pareto(draft, receipt, GdsScheduler(), {'variables': [
        {'kind': 'source_choice', 'goal_id': 'scan', 'type': 'int', 'bounds': [0, 1], 'choices': ['fixed', 'alternate']}]})
    assert result.mode == 'pareto' and seen == [['alternate']]
