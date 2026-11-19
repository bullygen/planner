"""События на линейной искусственной геометрии, без реальных станций и ПВЗ."""

from tests.app.antenna.test_antenna_state import checked_plan
from planner.plugins.scheduler.checker import check_schedule

from planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from planner.plugins.twin.antenna.antenna_state import antenna_state_at

from planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event


def outage(at=11, end=13, **extra):
    return {'type': 'station_outage', 'station_ids': ['A'],
            'at_utc': f'2026-10-09T00:00:{at:02d}Z', 'end_utc': f'2026-10-09T00:00:{end:02d}Z', **extra}


def test_event_history_plot_distinguishes_interrupted_exposure(monkeypatch):
    from matplotlib.axes import Axes

    from aps_app.adapters.web.plots import render_plot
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
    import planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    from aps_app.jobs.job_manager import JobManager
    from planner import MissionPlanner
    from planner.domain import ScheduleCandidate
    from planner.storage.local_project_store import ProjectStore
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
