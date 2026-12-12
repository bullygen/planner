"""Installed RunScript with real Python children and explicitly mocked container attestation."""

import json
import os
from pathlib import Path

import pytest
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.jobs.offline.container_executor import ContainerExecutor
from aps_app.jobs.offline.isolation import container_scope
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.offline_executor import execute_bundle
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import supervise_job
from aps_app.launcher.controller import Launcher
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.store import LaunchStore
from aps_app.scripts.bundle import declaration
from aps_app.scripts.operation import application_plugin

from planner import MissionPlanner
from planner.domain import EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.workflow import validate_pipeline
from planner.storage.local_project_store import ProjectStore

from .test_container_worker import FixtureRuntime

PROGRAM = '''import json, os
from pathlib import Path
from helper import transform
from planner import MissionPlanner
from planner.domain import MissionProject, DataProduct
from importlib import metadata
import planner
ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
value = json.loads(Path(ctx['inputs']['input']).read_text())['value']
with MissionPlanner(MissionProject(name='user-program'), plugins=()) as api:
    data = DataProduct(name='data', format_id='user-value', data={'value': transform(value, ctx['seed'])})
    result = api.inspect(data, get='data')
result['installed'] = Path(planner.__file__).resolve() == Path(metadata.distribution('asc-mission-planner').locate_file('planner/__init__.py')).resolve()
result['secret'] = os.environ.get('COORDINATOR_PRIVATE_SECRET')
result['pid'] = os.getpid()
from planner.client.remote import JobHandle, RemoteError
try:
    JobHandle(None, 'unreachable', 'revision').wait(timeout=.01)
    result['nested_refused'] = False
except RemoteError as error:
    result['nested_refused'] = error.code == '1005_REMOTE_NESTED_JOB'
Path(ctx['outputs']['answer']).write_text(json.dumps(result))
print('program finished')
'''
SCHEMA = {'type': 'object', 'required': ['value', 'installed', 'secret', 'pid', 'nested_refused'], 'additionalProperties': False,
    'properties': {'value': {'type': 'integer'}, 'installed': {'const': True}, 'secret': {'type': 'null'},
        'pid': {'type': 'integer'}, 'nested_refused': {'const': True}}}


class ScriptRuntime(FixtureRuntime):
    def authorize(self, plan):
        with container_scope(plan['volume_paths']['input'], plan['identity']):
            self.result = execute_bundle(plan['volume_paths']['input'], Path(plan['volume_paths']['workspace']) / 'work')
        self.snapshot.update(running=False, status='exited', pid=0, exit_code=0 if self.result['state'] == 'COMPLETE' else 1)


@pytest.fixture
def rig(tmp_path, database, monkeypatch):
    from aps_app.jobs.offline import isolation

    from planner.runtime import extensions
    plugin = application_plugin()
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: (plugin,))
    # A protocol fixture cannot claim real namespaces or read-only mounts.
    monkeypatch.setattr(isolation, 'validate_container', lambda *_: None)
    monkeypatch.setenv('COORDINATOR_PRIVATE_SECRET', 'must-not-reach-script')
    store = ProjectStore(tmp_path / 'server')
    project = store.create('script-project')
    incoming = store.put_artifact(project.name, b'{"value":7}', role='user-input')
    jobs = JobManager(store, plugins=(plugin,), queue_store=SQLQueueStore(database))
    with MissionPlanner(project, plugins=(plugin,)) as planner:
        manifest = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'a' * 64)
    environments = EnvironmentStore(database)
    environments.publish('scripts', manifest)
    runtime = ScriptRuntime()
    policy = LaunchPolicy({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'volumes'),
        'images': {manifest['digest']: manifest['image_ref']}, 'profiles': {'cpu': {'cpu_count': 1,
            'rss_bytes': 512 * 1024**2, 'pids': 128, 'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}})
    executor = ContainerExecutor(Launcher(policy, LaunchStore(tmp_path / 'launcher'), runtime, b'fixture-key' * 4), profile_id='cpu')
    def definition(program=PROGRAM, schema=SCHEMA, *, log_bytes=8192):
        return declaration(store, project.name, name='program', files={'main.py': program,
            'helper.py': 'def transform(value, seed):\n    return value * 2 + seed\n'}, entrypoint='main.py',
            inputs={'input': incoming}, outputs={'answer': {'path': 'answer.json', 'media_type': 'application/json',
                'max_bytes': 8192, 'json_schema': schema}}, seed=3, disk_bytes=32 * 1024**2, log_bytes=log_bytes)
    def enqueue(program=PROGRAM, schema=SCHEMA, *, pool=True, log_bytes=8192):
        subject = definition(program, schema, log_bytes=log_bytes)
        project.add_item(subject)
        store.save(project.name, project)
        if pool:
            jobs.queue.resources.configure_pool('scripts', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1}, executor='podman')
        return jobs.enqueue(project.name, 'run_script', subject.name,
            {'compute_budget': {'rss_bytes': 256 * 1024**2, 'cpu_count': 1, 'wall_time_s': 20., 'cpu_time_s': 20.}},
            'owner', project.fingerprint(), selected_environment=environments.select('scripts', 1))
    return store, project, jobs, executor, runtime, definition, enqueue, plugin


def test_script_requires_configured_isolated_pool_before_enqueue(rig):
    store, project, jobs, _, _, _, enqueue, _ = rig
    with pytest.raises(PlannerError, match='RESOURCE_EXECUTOR_UNAVAILABLE'):
        enqueue(pool=False)
    assert jobs.list() == []
    assert not list((store.project_path(project.name) / 'runs').glob('*/request.json'))


def test_process_worker_cannot_claim_or_run_script(rig):
    store, _, jobs, _, _, _, enqueue, _ = rig
    job = enqueue()
    with pytest.raises(PlannerError, match='RESOURCE_EXECUTOR_MISMATCH'):
        jobs.claim(job_id=job['id'], pool_id='scripts')
    jobs.queue.resources.configure_pool('local', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    assert jobs.claim(job_id=job['id'], pool_id='local') is None
    claim = jobs.claim(job_id=job['id'], pool_id='scripts', executor='podman')
    with pytest.raises(PlannerError, match='ISOLATED_EXECUTOR_REQUIRED'):
        supervise_job(store, jobs, claim, executor='connected')


def test_arbitrary_program_uses_installed_planner_and_declared_inputs_outputs(rig):
    store, project, jobs, executor, runtime, _, enqueue, _ = rig
    job = enqueue()
    request = jobs.read_request(job)
    assert request['execution_requirements'] == {'executor': 'podman', 'disk_bytes': 32 * 1024**2, 'disk_policy': 'monitored'}
    assert len(request['input_artifacts']) >= 5
    claim = jobs.claim(job_id=job['id'], pool_id='scripts', executor='podman')
    supervise_job(store, jobs, claim, executor='podman', container_executor=executor)
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', (final, getattr(runtime, 'result', None))
    result = store.open(project.name).get_item(final['result_name'])
    data = json.loads(store.read_artifact(project.name, result.artifacts['answer']))
    assert data['value'] == 17 and data['installed'] and data['secret'] is None and data['pid'] != os.getpid()
    assert b'program finished' in store.read_artifact(project.name, result.artifacts['log/stdout'])
    assert result.data['seed'] == 3 and runtime.starts == 1
    assert jobs.get(job['id'])['executor_stopped_at'] is not None


@pytest.mark.parametrize('program,code', [
    ('raise RuntimeError("user failure")\n', '1175_SCRIPT_EXIT_NONZERO'),
    ('print("x" * 20000)\n', '1180_SCRIPT_LOG_LIMIT'),
    ('import json,os\nfrom pathlib import Path\nc=json.loads(Path(os.environ["APS_SCRIPT_CONTEXT"]).read_text())\nPath(c["outputs"]["answer"]).write_text("42")\n', '1183_SCRIPT_OUTPUT_SCHEMA'),
    ('import json,os\nfrom pathlib import Path\nc=json.loads(Path(os.environ["APS_SCRIPT_CONTEXT"]).read_text())\nos.symlink("/etc/passwd",c["outputs"]["answer"])\n', '0531_JOB_BUNDLE_PATH'),
])
def test_failed_script_does_not_publish_and_retains_bounded_logs(rig, program, code):
    store, project, jobs, executor, runtime, _, enqueue, _ = rig
    job = enqueue(program, log_bytes=4096)
    before = store.open(project.name).fingerprint()
    claim = jobs.claim(job_id=job['id'], pool_id='scripts', executor='podman')
    supervise_job(store, jobs, claim, executor='podman', container_executor=executor)
    final = jobs.get(job['id'])
    assert final['status'] == 'FAILED' and code in final['error'], (final, runtime.result)
    assert store.open(project.name).fingerprint() == before
    directory = store.project_path(project.name) / 'runs' / job['id']
    assert (directory / 'worker.log').stat().st_size <= 4096 + 32


def test_direct_api_and_nested_pipeline_do_not_execute_script(rig):
    store, project, _, _, _, definition, _, plugin = rig
    program = definition()
    project.add_item(program)
    with MissionPlanner(project, plugins=(plugin,), artifact_store=store) as planner:
        with pytest.raises(Exception, match='SCRIPT_ISOLATION_REQUIRED'):
            planner.run_script(program)
        graph = PipelineDefinition(name='nested', profile=EngineProfile(name='explicit'),
            steps={'script': {'operation': 'run_script', 'obj': '@program'}})
        with pytest.raises(PlannerError, match='PIPELINE_OPERATION'):
            validate_pipeline(planner, graph, bindings={'program': program.name})
