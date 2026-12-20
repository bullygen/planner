"""Public Python refusals retain both the exception contract and an APS number."""
from types import SimpleNamespace

import pytest

from planner.client.remote import JobHandle, RemotePlanner
from planner.client.study import summarize, world_input
from planner.client.training_archive import TrainingArchive
from planner.domain import MissionProject
from planner.errors import PlannerError, RemoteError
from planner.program_source import project_program, surface_coordinate
from planner.storage.local_project_store import ProjectStore
from planner.storage.payloads import externalize


def test_study_inputs_have_specific_diagnostics(tmp_path):
    project = MissionProject(name='empty')
    with pytest.raises(PlannerError, match=r'^\d{4}_STUDY_WORLD_CARDINALITY:'):
        world_input(project)
    world = SimpleNamespace(format_id='experiment-system-1.0', data={'model_bindings': []})
    with pytest.raises(PlannerError, match=r'^\d{4}_STUDY_COMPONENT_BINDING_CARDINALITY:'):
        world_input(SimpleNamespace(get_items=lambda: [world]), 'missing')
    with pytest.raises(PlannerError, match=r'^\d{4}_STUDY_SERIES_INVALID:'):
        summarize([{'x': 1, 'y': 'unknown'}], x='x', y='y', directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_remote_wait_timeouts_keep_their_type(monkeypatch):
    job = JobHandle(None, 'job', 'revision')
    with pytest.raises(TimeoutError, match=r'^\d{4}_REMOTE_JOB_WAIT_TIMEOUT:'):
        job.wait(timeout=1e-100)

    def unavailable(self, timeout):
        raise RemoteError('REMOTE_UNAVAILABLE', 'network')

    times = iter((0., 0., 2.))
    monkeypatch.setattr(JobHandle, '_state', unavailable)
    monkeypatch.setattr('planner.client.remote.time', SimpleNamespace(monotonic=lambda: next(times)))
    with pytest.raises(TimeoutError, match=r'^\d{4}_REMOTE_JOB_POLL_TIMEOUT:'):
        job.wait(timeout=1.)


def test_project_storage_errors_keep_their_type(tmp_path):
    store = ProjectStore(tmp_path)
    with pytest.raises(FileNotFoundError, match=r'^0945_PROJECT_NOT_FOUND:'):
        store.open('absent')
    with pytest.raises(PlannerError, match=r'^\d{4}_PAYLOAD_THRESHOLD_INVALID:'):
        externalize({}, store, 'absent', threshold_bytes=-1)
    archive = TrainingArchive(store, MissionProject(name='test'))
    with pytest.raises(PlannerError, match=r'^\d{4}_ARCHIVE_EPISODE_INDEX_INVALID:'):
        archive.episode_index(SimpleNamespace(artifacts=[]))


def test_program_diagnostics():

    with pytest.raises(PlannerError, match=r'^\d{4}_PROJECT_WORLD_MODULES_INVALID:'):
        project_program('test', inputs='input', worlds=['world'])
    with pytest.raises(PlannerError, match=r'^\d{4}_SURFACE_COORDINATE_INVALID:'):
        surface_coordinate('edit', model='telescope', polygon=-1, axis='x', title='position')


def test_remote_errors_keep_the_returned_code():
    for payload in ({'error_code': '0316_DOC_REVISION_CHANGED'},
                    {'code': '0316_DOC_REVISION_CHANGED', 'message': 'changed'}):
        response = SimpleNamespace(status_code=409, json=lambda: payload)
        with pytest.raises(RemoteError, match=r'^0316_DOC_REVISION_CHANGED:'):
            RemotePlanner._response(response)


def test_malformed_url_is_rejected_before_connection():
    for url in ('https://[', 'https://localhost:70000'):
        with pytest.raises(RemoteError, match='REMOTE_URL_INVALID'):
            RemotePlanner(url, project_id='project', token='test')


def test_engine_cleanup_reports_all_failures():
    from planner.runtime.registry import EngineRegistry

    def broken():
        raise OSError('provider')

    registry = EngineRegistry(plugins=())
    registry.engines = {key: SimpleNamespace(close=broken) for key in ('one', 'two')}
    with pytest.raises(ExceptionGroup, match=r'^\d{4}_ENGINE_SHUTDOWN_FAILED:') as caught:
        registry.close()
    assert len(caught.value.exceptions) == 2
    assert all(type(error) is OSError for error in caught.value.exceptions)
