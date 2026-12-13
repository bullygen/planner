"""Installed wheel queue/collector with fault-injected transport, never Podman acceptance.

The environment carries an OCI identity, so the installed-package guard must
remain enabled: this integration suite requires check_tests.py --mode installed.
"""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.db.schema import job_leases
from aps_app.jobs.offline.bundle import verify_bundle
from aps_app.jobs.offline.container_executor import ContainerExecutor, claim_file
from aps_app.jobs.offline.container_worker import recover_containers
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.offline_executor import execute_bundle
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import recover_orphans, supervise_job
from aps_app.launcher.controller import Launcher
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.store import LaunchStore
from sqlalchemy import select

from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


class FixtureRuntime:
    def __init__(self):
        self.snapshot = self.plan = None
        self.starts = 0
        self.lose_start = self.descendants = self.hold = False
        self.on_authorize = lambda: None
        self.cpu = .01

    def prepare(self, plan, payload):
        self.plan = plan
        request, bundle, _ = verify_bundle(plan['volume_paths']['input'])
        assert bundle['request_sha256'] == payload['request_sha256']
        assert request['provenance']['environment']['manifest_digest'] == payload['environment_digest']

    def inspect(self, plan, container):
        return deepcopy(self.snapshot)

    def create(self, plan):
        self.snapshot = {'id': 'e' * 64, 'running': False, 'status': 'created', 'pid': 0, 'exit_code': 0, 'oom_killed': False}

    def start(self, container):
        self.starts += 1
        self.snapshot.update(running=True, status='running', pid=123)
        if self.lose_start:
            raise RuntimeError('injected lost start response')

    def verify_kernel(self, plan, snapshot):
        return {'method': 'fixture; not kernel evidence', 'pid': 123}

    def usage(self, record):
        return {'cpu_time_s': self.cpu, 'memory_peak_bytes': 1024, 'processes': int(self.snapshot['running']), 'oom_kill': 0}

    def authorize(self, plan):
        self.on_authorize()
        if not self.hold:
            result = execute_bundle(plan['volume_paths']['input'], Path(plan['volume_paths']['workspace']) / 'work')
            assert result['state'] == 'COMPLETE', result
            self.snapshot.update(running=False, status='exited', pid=0)

    def stop(self, container):
        self.snapshot.update(running=False, status='exited', pid=0, exit_code=137)

    def stopped(self, record, snapshot):
        if self.descendants:
            raise PlannerError('0626_LAUNCH_STOP_UNCONFIRMED', 'fixture surviving descendant')
        return {'method': 'fixture; not kernel evidence', 'container_id': snapshot['id'], 'exit_code': snapshot['exit_code']}


@pytest.fixture
def rig(tmp_path, database, monkeypatch):
    from planner.runtime import extensions
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: ())
    store = ProjectStore(tmp_path / 'server')
    project = store.create('container-fixture')
    project.add_item(DataProduct(name='input', format_id='fixture', data={'value': 7}))
    project.add_item(PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
        steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    store.save(project.name, project)
    image = 'example.invalid/aps@sha256:' + 'a' * 64
    with MissionPlanner(project, plugins=()) as planner:
        manifest = export_environment(planner=planner, image_ref=image, allow_checkout=True)
    environments = EnvironmentStore(database)
    environments.publish('fixture', manifest)
    jobs = JobManager(store, plugins=(), queue_store=SQLQueueStore(database))
    jobs.queue.resources.configure_pool('container', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1}, executor='podman')
    job = jobs.enqueue(project.name, 'run_pipeline', 'graph', {'bindings': {'input': 'input'},
        'compute_budget': {'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 20., 'cpu_time_s': 20., 'cancel_grace_s': .01}},
        'operator', project.fingerprint(), selected_environment=environments.select('fixture', 1))
    claim = jobs.claim(job_id=job['id'], pool_id='container', executor='podman')
    policy = LaunchPolicy({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'volumes'),
        'images': {manifest['digest']: image}, 'profiles': {'cpu': {'cpu_count': 1, 'rss_bytes': 512 * 1024**2,
            'pids': 128, 'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}})
    runtime = FixtureRuntime()
    executor = ContainerExecutor(Launcher(policy, LaunchStore(tmp_path / 'launcher'), runtime, b'fixture-key' * 4), profile_id='cpu')
    return store, jobs, claim, executor, runtime


def reserved(jobs):
    return jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs']


def test_queue_to_launcher_to_collector_uses_original_request_and_stop_proof(rig):
    store, jobs, job, executor, runtime = rig
    assert reserved(jobs) == 1
    supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE' and reserved(jobs) == 0
    assert runtime.starts == 1
    assert store.open(job['project_id']).get_item(final['result_name']).data['steps']['read']['output']['value'] == {'value': 7}
    with jobs.queue.database.transaction() as connection:
        proof = json.loads(connection.execute(select(job_leases.c.stop_receipt)).scalar_one())
    assert proof['reason'] == 'container_stop_proved' and proof['launcher']['phase'] == 'STOPPED'


def test_lost_start_response_is_stopped_and_never_blindly_started_again(rig):
    store, jobs, job, executor, runtime = rig
    runtime.lose_start = True
    with pytest.raises(RuntimeError, match='lost start'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert runtime.starts == 1 and reserved(jobs) == 0
    assert jobs.get(job['id'])['executor_stopped_at'] is not None


def test_unconfirmed_stop_holds_capacity_and_container_recovery_requires_proof(rig, monkeypatch):
    store, jobs, job, executor, runtime = rig
    runtime.lose_start = runtime.descendants = True
    with pytest.raises(PlannerError, match='LAUNCH_STOP_UNCONFIRMED'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert reserved(jobs) == 1
    monkeypatch.setattr(jobs.queue, 'clock', lambda: job['lease_expires_at'] + 100)
    assert recover_orphans(jobs, pool_id='container') == []
    assert recover_containers(jobs, executor, pool_id='container') == []
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    assert json.loads((directory / 'container-recovery-error.json').read_text())['code'] == '0626_LAUNCH_STOP_UNCONFIRMED'
    assert reserved(jobs) == 1
    runtime.descendants = False
    assert recover_containers(jobs, executor, pool_id='container') == [job['id']]
    assert jobs.get(job['id'])['status'] == 'PAUSED' and reserved(jobs) == 0
    with jobs.queue.database.transaction() as connection:
        proof = json.loads(connection.execute(select(job_leases.c.stop_receipt)).scalar_one())
    assert proof['reason'] == 'container_stop_proved'


def test_cancel_stops_whole_attempt_before_releasing_capacity(rig):
    store, jobs, job, executor, runtime = rig
    runtime.hold = True
    runtime.on_authorize = lambda: jobs.request(job['id'], 'cancel')
    supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert jobs.get(job['id'])['status'] == 'CANCELLED' and reserved(jobs) == 0


def test_kernel_cpu_accounting_triggers_stop(rig):
    store, jobs, job, executor, runtime = rig
    runtime.hold, runtime.cpu = True, 21
    supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert jobs.get(job['id'])['status'] == 'FAILED' and reserved(jobs) == 0
    assert '0212_COMPUTE_BUDGET_EXHAUSTED' in jobs.get(job['id'])['error']
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    assert json.loads((directory / claim_file(job['fencing_token'])).read_text())['stop_receipt']['phase'] == 'STOPPED'


def test_published_result_recovers_lost_sql_ack_without_second_start(rig, monkeypatch):
    store, jobs, job, executor, runtime = rig
    original, calls = jobs.acknowledge_publication, []
    def acknowledge(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise OSError('lost acknowledgement after project commit')
        return original(*args, **kwargs)
    monkeypatch.setattr(jobs, 'acknowledge_publication', acknowledge)
    supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert jobs.get(job['id'])['status'] == 'COMPLETE' and runtime.starts == 1
    assert len(calls) == 2 and reserved(jobs) == 0


def test_launcher_cannot_replace_approved_image_for_the_same_manifest(rig):
    store, jobs, job, executor, runtime = rig
    identifier = next(iter(executor.launcher.policy.images))
    executor.launcher.policy.images[identifier] = 'example.invalid/other@sha256:' + 'b' * 64
    with pytest.raises(PlannerError, match='LAUNCH_ENVIRONMENT_IMAGE_MISMATCH'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert runtime.starts == 0 and reserved(jobs) == 0


def test_real_podman_transport_refuses_local_guard_without_stranding_reservation(rig):
    from aps_app.launcher.podman import PodmanDriver
    store, jobs, job, executor, _ = rig
    executor.launcher.driver = PodmanDriver()
    with pytest.raises(PlannerError, match='LAUNCH_LOCAL_GUARD'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert reserved(jobs) == 0
    with jobs.queue.database.transaction() as connection:
        proof = json.loads(connection.execute(select(job_leases.c.stop_receipt)).scalar_one())
    assert proof['launcher']['stop_proof']['method'] == 'no-create-intent'


@pytest.mark.parametrize('requirement,code', [({'disk_bytes': 1024}, '0299_DISK_ADMISSION_UNAVAILABLE'),
                                           ({'blas_threads': 0}, '0402_EXECUTION_REQUIREMENTS_INVALID')])
def test_unsupported_requirements_do_not_silently_reach_container(rig, monkeypatch, requirement, code):
    store, jobs, job, executor, runtime = rig
    original = jobs.read_request
    monkeypatch.setattr(jobs, 'read_request', lambda *args, **kwargs: original(*args, **kwargs) | {'execution_requirements': requirement})
    with pytest.raises(PlannerError, match=code):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert runtime.starts == 0 and reserved(jobs) == 0


def test_incomplete_previous_cpu_accounting_cannot_reset_budget_on_resume(rig):
    from planner.storage.local_project_store import atomic_json
    store, jobs, job, executor, runtime = rig
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    atomic_json(directory / 'usage.json', {'wall_time_s': 1., 'cpu_time_s': .2, 'cpu_accounting_complete': False})
    with pytest.raises(PlannerError, match='JOB_USAGE_UNCONFIRMED'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert runtime.starts == 0 and reserved(jobs) == 0


def test_docker_worker_config_selects_its_own_driver(tmp_path):
    import json
    from aps_app.jobs.offline.container_executor import ContainerExecutor

    key = tmp_path / 'key'
    key.write_text('ab' * 32)
    key.chmod(0o600)
    policy = tmp_path / 'policy'
    policy.write_text(json.dumps({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'job'),
        'profiles': {'cpu': {'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'pids': 128, 'wall_time_s': 60,
                              'tmpfs_bytes': 64 * 1024**2}}, 'images': {'b' * 64: 'example@sha256:' + 'c' * 64}}))
    config = tmp_path / 'config'
    config.write_text(json.dumps({'format_id': 'aps-coordinator-launcher-1.0', 'key_file': str(key),
        'policy': str(policy), 'profile_id': 'cpu', 'state': str(tmp_path / 'state')}))
    executor = ContainerExecutor.from_config(config, executor='docker')
    from aps_app.launcher.docker import DockerDriver
    assert isinstance(executor.launcher.driver, DockerDriver)
    assert executor.launcher.policy.executor == 'docker'


def test_container_checks_executor_before_preparing_input(rig, monkeypatch):
    store, jobs, job, executor, runtime = rig
    original = jobs.read_request

    def request(*args, **kwargs):
        value = original(*args, **kwargs)
        return value | {'execution_requirements': {'executor': 'docker'}}

    monkeypatch.setattr(jobs, 'read_request', request)
    with pytest.raises(PlannerError, match='ISOLATED_EXECUTOR_REQUIRED'):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    assert runtime.plan is None and reserved(jobs) == 0
