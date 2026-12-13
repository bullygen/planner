"""Worker restoration, committed-result retry and uncertain external side effects."""

import json

import pytest

from planner.runtime.extensions import ApplicationPlugin
from aps_app.db.schema import job_envelopes
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.run_controller import execute_job
from planner.domain import DataProduct, JobEnvelope
from planner.ports.tasks import ScenarioTask
from planner.storage.local_project_store import ProjectStore, atomic_json


class CopyValue(ScenarioTask):
    TASK = 'copy_value'
    RESULT_TYPES = (DataProduct,)
    calls = 0

    def run_dataproduct(self, obj, attributes):
        type(self).calls += 1
        return self.keep(DataProduct(name='copy', format_id=obj.format_id, data=dict(obj.data)))


class ExternalValue(CopyValue):
    TASK = 'external_value'
    SIDE_EFFECT_CLASS = 'external'

    def run_dataproduct(self, obj, attributes):
        type(self).calls += 1
        # The remote side might have accepted the command before this failure.
        raise RuntimeError('remote acknowledgement lost')


class NestedExternal(CopyValue):
    TASK = 'nested_external'

    def run_dataproduct(self, obj, attributes):
        return self.planner.run_task(obj, task='external_value')


@pytest.fixture
def context(tmp_path, monkeypatch):
    plugin = ApplicationPlugin(name='job-laboratory', tasks=(CopyValue, ExternalValue, NestedExternal))
    monkeypatch.setattr('planner.runtime.extensions.installed_plugins', lambda: (plugin,))
    monkeypatch.setattr(CopyValue, 'calls', 0)
    monkeypatch.setattr(ExternalValue, 'calls', 0)
    store = ProjectStore(tmp_path)
    project = store.create('jobs')
    reference = store.put_artifact(project.name, b'physical input fixture', media_type='application/octet-stream')
    project.add_item(DataProduct(name='input', format_id='literal', data={'value': 7}, artifacts={'sample': reference}))
    store.save(project.name, project)
    return store, project, JobManager(store, plugins=(plugin,)), reference


def submit(context, task='copy_value'):
    store, project, jobs, _ = context
    job = jobs.enqueue(project.name, 'run_task', 'input', {'task': task}, 'operator', project.fingerprint())
    directory = store.project_path(project.name) / 'runs' / job['id']
    return job, directory


def test_canonical_roundtrip_stable_key_and_independent_request_ids(context):
    _, _, jobs, reference = context
    first, directory = submit(context)
    second, _ = submit(context)
    one = JobEnvelope.from_dict(jobs.read_request(first))
    two = JobEnvelope.from_dict(jobs.read_request(second))
    assert one.job_id != two.job_id and one.idempotency_key == two.idempotency_key
    assert [item.to_dict() for item in one.input_artifacts] == [reference.to_dict()]
    assert JobEnvelope.from_dict(json.loads(json.dumps(one.to_dict()))).fingerprint() == one.fingerprint()
    assert one.input_project.sha256 and (directory / 'input-project.json').exists()
    with pytest.raises(ValueError):
        JobEnvelope.from_dict(one.to_dict() | {'engine_digest': '0' * 64})


def test_revision_job_denies_dynamically_nested_external_operation(context):
    store, project, jobs, _ = context
    from planner.errors import PlannerError
    revision = {'project_id': project.name, 'branch_id': 'work', 'revision': 'fixed', 'user_id': 'operator'}
    def enqueue(task):
        return jobs.enqueue(project.name, 'run_task', 'input', {'task': task}, 'operator', project.fingerprint(),
                            project_snapshot=project, revision_context=revision)
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        enqueue('external_value')
    from planner.domain import EngineProfile, PipelineDefinition
    plan = store.open(project.name)
    plan.add_item(PipelineDefinition(name='steps', profile=EngineProfile(name='explicit'), steps={
        'first': {'operation': 'run_task', 'task': 'copy_value', 'obj': '@entry'},
        'second': {'operation': 'run_task', 'attributes': {'task': 'external_value'}, 'obj': '@first'},
    }))
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        jobs.enqueue(project.name, 'run_pipeline', 'steps', {'bindings': {'entry': 'input'}}, 'operator',
                     plan.fingerprint(), project_snapshot=plan, revision_context=revision)
    assert jobs.list() == []
    job = enqueue('nested_external')
    claim = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'FAILED' and '0942_PROJECT_FORBIDDEN' in final['error']
    assert ExternalValue.calls == 0
    assert not (store.project_path(project.name) / 'runs' / job['id'] / 'external-effect.json').exists()


@pytest.mark.parametrize('target', ['request', 'snapshot', 'artifact', 'missing', 'invalid_json'])
def test_worker_rejects_modified_inputs_before_provider_call(context, target):
    store, project, jobs, reference = context
    job, directory = submit(context)
    if target == 'request':
        value = json.loads((directory / 'request.json').read_text())
        atomic_json(directory / 'request.json', value | {'owner': 'someone-else'})
    elif target == 'snapshot':
        atomic_json(directory / 'input-project.json', {'replacement': True})
    elif target == 'artifact':
        (store.project_path(project.name) / reference.relative_path).write_bytes(b'changed input')
    elif target == 'missing':
        (store.project_path(project.name) / reference.relative_path).unlink()
    else:
        (directory / 'request.json').write_text('not JSON')
    claim = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], claim['token'])
    failed = jobs.get(job['id'])
    assert failed['status'] == 'FAILED'
    assert any(code in failed['error'] for code in
               ('0542_JOB_INPUT_CHANGED', '0085_ARTIFACT_CORRUPTED', '0543_JOB_INPUT_MISSING', '0536_JOB_ENVELOPE_INVALID'))
    assert CopyValue.calls == 0 and not (directory / 'journal.json').exists()


def test_legacy_request_and_database_still_execute(context):
    store, _, jobs, _ = context
    job, directory = submit(context)
    request = jobs.read_request(job)
    old_keys = ('operation', 'object_name', 'attributes', 'owner', 'execution_kind',
                'execution_requirements', 'operation_contract', 'project_fingerprint')
    atomic_json(directory / 'request.json', {key: request[key] for key in old_keys})
    with jobs.queue.database.transaction(write=True) as db:
        db.execute(job_envelopes.delete().where(job_envelopes.c.job_id == job['id']))
    claim = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], claim['token'])
    assert jobs.get(job['id'])['status'] == 'COMPLETE' and CopyValue.calls == 1


def test_crash_after_atomic_project_commit_recovers_without_running_provider_again(context, monkeypatch):
    store, project, jobs, _ = context
    job, directory = submit(context)
    claim = jobs.claim(job_id=job['id'])
    original = ProjectStore.mutate

    class ProcessDied(BaseException):
        pass

    def commit_then_die(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise ProcessDied()

    with monkeypatch.context() as patch:
        patch.setattr(ProjectStore, 'mutate', commit_then_die)
        with pytest.raises(ProcessDied):
            execute_job(store.root, job['id'], claim['token'])
    assert jobs.get(job['id'])['status'] == 'RUNNING' and CopyValue.calls == 1
    fingerprint = store.open(project.name).fingerprint()
    jobs.update(job['id'], claim['token'], status='PAUSED')
    jobs.request(job['id'], 'resume')
    retry = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], retry['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE' and CopyValue.calls == 1
    assert store.open(project.name).fingerprint() == fingerprint
    assert json.loads((directory / 'manifest.json').read_text()) == store.open(project.name).get_item(job['id']).to_dict()
    assert store.open(project.name).get_item(final['result_name']).data == {'value': 7}


@pytest.mark.parametrize('task', ['external_value', 'nested_external'])
def test_uncertain_external_effect_is_not_repeated_on_resume(context, task):
    store, _, jobs, _ = context
    job, directory = submit(context, task)
    claim = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], claim['token'])
    assert jobs.get(job['id'])['status'] == 'FAILED' and ExternalValue.calls == 1
    assert (directory / 'external-effect.json').exists()
    # Model the supervisor retaining an interrupted process as PAUSED.
    jobs.update(job['id'], claim['token'], status='PAUSED')
    jobs.request(job['id'], 'resume')
    retry = jobs.claim(job_id=job['id'])
    execute_job(store.root, job['id'], retry['token'])
    failed = jobs.get(job['id'])
    assert failed['status'] == 'FAILED' and '0552_JOB_RETRY_UNSAFE' in failed['error']
    assert ExternalValue.calls == 1
