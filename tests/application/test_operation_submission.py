"""Real domain units and module compatibility are checked before a worker is created."""

import pytest

from mission_planner.app.job_manager import JobManager
from mission_planner.errors import PlannerError
from fixtures.spacecraft import demo_intent
from mission_planner.storage.local_project_store import ProjectStore


def test_transition_rejects_wrong_units_before_queue_or_model_call(tmp_path, monkeypatch):
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    def forbidden(*args, **kwargs):
        raise AssertionError('No simulator calls during operation admission')
    monkeypatch.setattr(SoapTwin, 'simulate_nominal', forbidden)
    store = ProjectStore(tmp_path)
    project = store.create('units')
    intent = demo_intent(scan_count=1, exposure_s=3.)
    project.add_item(intent)
    store.save(project.name, project)
    jobs = JobManager(store)
    attributes = {'task': 'check_spacecraft_transition', 'goal_id': intent.goals.get_items()[0].name,
                  'start_epoch': intent.scenario.epoch_utc, 'requested_duration_s': intent.scenario.time_quantum_s,
                  'required_momentum_margin': {'value': 1., 'unit': 'm'}}
    from mission_planner.app.manipulator import MissionPlanner
    valid = attributes | {'required_momentum_margin': {'value': 1., 'unit': 'N m s'}}
    assert MissionPlanner(project).validate_request('run_task', intent, valid) == valid
    with pytest.raises(PlannerError, match='UNIT'):
        jobs.enqueue(project.name, 'run_task', intent.name, attributes, 'operator', project.fingerprint())
    assert not jobs.list() and not list((store.project_path(project.name) / 'runs').iterdir())
    assert store.open(project.name).fingerprint() == project.fingerprint()


def test_profile_compatibility_fails_before_scheduling(tmp_path, monkeypatch):
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    def forbidden(*args, **kwargs):
        raise AssertionError('No scheduler calls during operation admission')
    monkeypatch.setattr(GdsScheduler, 'plan', forbidden)
    store = ProjectStore(tmp_path)
    project = store.create('compatibility')
    intent = demo_intent(scan_count=1, exposure_s=3.)
    intent.scenario.profile.twin = 'antenna'
    project.add_item(intent)
    store.save(project.name, project)
    jobs = JobManager(store)
    with pytest.raises(PlannerError, match='ENGINE_SCENARIO_MISMATCH'):
        jobs.enqueue(project.name, 'evaluate', intent.name, {}, 'operator', project.fingerprint())
    assert not jobs.list() and not list((store.project_path(project.name) / 'runs').iterdir())
