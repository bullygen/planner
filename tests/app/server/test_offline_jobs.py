"""Detached input/output protocol, with the same queue, MSB dispatch and publication."""

import json
import os
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
from aps_app.jobs.offline.bundle import prepare_bundle, verify_bundle
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.offline_executor import execute_bundle
from aps_app.jobs.offline.output_collector import collect_bundle
from aps_app.jobs.queue.store import SQLQueueStore

from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json, file_digest


@pytest.fixture
def attempt(tmp_path, database, request):
    store = ProjectStore(tmp_path / 'server')
    project = store.create('offline')
    ref = store.put_artifact(project.name, b'fixture input', role=getattr(request, 'param', 'input'), media_type='text/plain')
    project.add_item(DataProduct(name='input', format_id='fixture', data={'value': 7, 'payload': ref.to_dict()}))
    project.add_item(PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
        steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    store.save(project.name, project)
    jobs = JobManager(store, queue_store=SQLQueueStore(database))
    job = jobs.enqueue(project.name, 'run_pipeline', 'graph', {'bindings': {'input': 'input'}},
        'operator', project.fingerprint(), project_snapshot=project,
        revision_context={'project_id': project.name, 'branch_id': 'work', 'revision': 'fixed', 'user_id': 'operator'})
    claim = jobs.claim(job_id=job['id'])
    bundle = prepare_bundle(store, jobs, claim, tmp_path / 'input')
    return store, jobs, claim, bundle, tmp_path / 'work', ref


def run(attempt):
    store, jobs, job, bundle, work, _ = attempt
    result = execute_bundle(bundle, work)
    assert result['state'] == 'COMPLETE', result
    assert jobs.get(job['id'])['status'] == 'RUNNING'
    assert job['id'] not in {item.name for item in store.open(job['project_id']).get_items()}
    return result


def collect(attempt, **options):
    store, jobs, job, bundle, work, _ = attempt
    return collect_bundle(store, jobs, job, bundle, work, **options)


def test_private_execution_uses_only_declared_inputs_and_publishes_after_collection(attempt, monkeypatch):
    store, jobs, job, bundle, work, ref = attempt
    # Server files and secrets are absent from both input and private ProjectStore.
    (store.root / 'system').mkdir(exist_ok=True)
    (store.root / 'system' / 'not-for-jobs').write_text('server credential')
    before = store.open(job['project_id']).fingerprint()
    import sqlalchemy.engine
    from aps_app.jobs import offline_executor
    invoke = offline_executor.invoke_request

    def observe_control(planner, request):
        signal = work / 'control.json'
        atomic_json(signal, {'action': 'cancel'})
        try:
            assert planner.engine_context.cancelled()
        finally:
            signal.unlink()
        assert not planner.engine_context.cancelled()
        return invoke(planner, request)

    with monkeypatch.context() as patch:
        patch.setattr(offline_executor, 'invoke_request', observe_control)
        patch.setattr(sqlalchemy.engine.Engine, 'connect', lambda *_: pytest.fail('executor connected to SQL'))
        result = execute_bundle(bundle, work)
    assert result['state'] == 'COMPLETE', result
    assert store.open(job['project_id']).fingerprint() == before
    assert not (work / 'data/system/not-for-jobs').exists()
    assert not any(path.name.endswith('.sqlite') for path in work.rglob('*'))
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_RUNNING'):
        collect(attempt)
    receipt = collect(attempt, executor_stopped=True)
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE'
    project = store.open(job['project_id'])
    assert project.get_item(final['result_name']).data['steps']['read']['output']['value']['value'] == 7
    assert project.get_item(job['id']).provenance['fencing_token'] == job['fencing_token']
    assert receipt['request_sha256'] == verify_bundle(bundle)[1]['request_sha256']
    assert store.read_artifact(job['project_id'], ref) == b'fixture input'


@pytest.mark.parametrize('target', ['snapshot', 'artifact', 'request'])
def test_corrupt_staged_input_never_dispatches(attempt, target):
    _, _, _, bundle, work, ref = attempt
    request, _, _ = verify_bundle(bundle)
    path = bundle / ('request.json' if target == 'request' else 'artifacts/' +
        (request['input_project']['relative_path'] if target == 'snapshot' else ref.relative_path))
    path.chmod(0o644)
    path.write_text('{}')
    with pytest.raises((PlannerError, ValueError)):
        execute_bundle(bundle, work)
    assert not (work / 'run/journal.json').exists()


@pytest.mark.parametrize('target', ['project', 'artifact', 'symlink'])
def test_collector_rejects_corrupt_or_escaping_outputs_without_project_commit(attempt, target, tmp_path):
    store, jobs, job, _, work, ref = attempt
    run(attempt)
    before = store.open(job['project_id']).fingerprint()
    path = work / 'data/projects' / job['project_id'] / ref.relative_path
    if target == 'project':
        atomic_json(work / 'run/output-project.json', {'changed': True})
    elif target == 'artifact':
        path.write_bytes(b'damaged')
    else:
        outside = tmp_path / 'outside'
        path.parent.rename(outside)
        path.parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(PlannerError):
        collect(attempt, executor_stopped=True)
    assert store.open(job['project_id']).fingerprint() == before
    assert jobs.get(job['id'])['status'] == 'RUNNING'


def test_stale_generation_and_running_executor_cannot_publish(attempt):
    store, jobs, job, bundle, work, _ = attempt
    run(attempt)
    jobs.update(job['id'], job['token'], status='PAUSED')
    jobs.request(job['id'], 'resume')
    newer = jobs.claim(job_id=job['id'])
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'):
        collect(attempt, executor_stopped=True)
    with pytest.raises(PlannerError, match='JOB_OUTPUT_INVALID'):
        collect_bundle(store, jobs, newer, bundle, work, executor_stopped=True)


def test_committed_publication_recovers_after_lost_queue_ack(attempt, monkeypatch):
    store, jobs, job, _, _, _ = attempt
    run(attempt)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, 'acknowledge_publication', lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError('lost ack')))
        with pytest.raises(RuntimeError, match='lost ack'):
            collect(attempt, executor_stopped=True)
    before = store.open(job['project_id']).fingerprint()
    assert jobs.get(job['id'])['status'] == 'RUNNING'
    assert collect(attempt, executor_stopped=True)['reconciled'] is True
    assert store.open(job['project_id']).fingerprint() == before
    assert jobs.get(job['id'])['status'] == 'COMPLETE'


def _stop_collector_at_checkpoint(point, root, job_id, bundle, work):
    from aps_app.jobs.offline import output_collector

    store = ProjectStore(Path(root))
    manager = JobManager(store)
    job = manager.get(job_id)
    directory = store.project_path(job['project_id'])/'runs'/job_id
    def terminate(*args, **kwargs):
        os._exit(76)
    if point == 'artifacts':
        store.mutate = terminate
    elif point == 'project':
        write = output_collector.atomic_json
        def stop_at_manifest(path, value):
            if path == directory/'manifest.json':
                terminate()
            return write(path, value)
        output_collector.atomic_json = stop_at_manifest
    elif point == 'ack':
        manager.acknowledge_publication = terminate
    else:
        raise ValueError(point)
    collect_bundle(store, manager, job, Path(bundle), Path(work), executor_stopped=True)
    raise AssertionError('Collector did not reach the requested checkpoint')


@pytest.mark.parametrize('point', ['artifacts', 'project', 'ack'])
def test_recovery_after_project_commit_preserves_offline_packet(attempt, point):
    from aps_app.jobs.execution.publication import reconcile_completion

    store, jobs, claim, bundle, work, _ = attempt
    run(attempt)
    directory = store.project_path(claim['project_id'])/'runs'/claim['id']
    expected = json.loads((work/'output.json').read_bytes())
    result = subprocess.run([sys.executable, '-I', __file__, point, str(store.root), claim['id'], str(bundle), str(work)],
                            env={**os.environ, 'APS_DATABASE_URL': jobs.queue.database.engine.url.render_as_string(hide_password=False)})
    assert result.returncode == 76
    assert jobs.get(claim['id'])['status'] == 'RUNNING'
    assert (directory/'manifest.json').exists() == (point == 'ack')
    assert json.loads((directory/'offline-output.json').read_bytes()) == expected
    before = store.open(claim['project_id']).fingerprint()
    if point == 'artifacts':
        assert not reconcile_completion(store, jobs, claim)
        assert store.open(claim['project_id']).get_item(claim['id']) is None
        collect(attempt, executor_stopped=True)
    else:
        assert reconcile_completion(store, jobs, claim)
        assert store.open(claim['project_id']).fingerprint() == before
    assert jobs.get(claim['id'])['status'] == 'COMPLETE'
    assert file_digest(directory/'manifest.json') == expected['manifest_sha256']
    assert file_digest(directory/'output-project.json') == expected['project_sha256']


def test_changed_installed_runtime_fails_before_operation(attempt, monkeypatch):
    _, jobs, job, bundle, work, _ = attempt
    monkeypatch.setattr('aps_app.jobs.offline_executor.executor_manifest', lambda: {'changed': True})
    receipt = execute_bundle(bundle, work)
    assert receipt['state'] == 'FAILED' and receipt['error']['code'] == '1623_VERSION_MISMATCH'
    assert not (work / 'run/journal.json').exists()
    collect(attempt, executor_stopped=True)
    assert jobs.get(job['id'])['status'] == 'FAILED'


def test_resealed_output_cannot_change_manifest_binding(attempt):
    _, _, _, _, work, _ = attempt
    run(attempt)
    path = work / 'run/manifest.json'
    manifest = json.loads(path.read_text())
    manifest['pipeline']['obj'] = 'another-input'
    atomic_json(path, manifest)
    receipt = json.loads((work / 'output.json').read_text())
    atomic_json(work / 'output.json', receipt | {'manifest_sha256': file_digest(path)})
    with pytest.raises(PlannerError, match='JOB_OUTPUT_INVALID'):
        collect(attempt, executor_stopped=True)


def test_retry_retains_budget_spent_by_previous_attempt(attempt, tmp_path):
    store, jobs, job, _, _, _ = attempt
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    limits = jobs.read_request(job)['attributes']['compute_budget']
    atomic_json(directory / 'usage.json', {'wall_time_s': limits['wall_time_s'] + 1})
    atomic_json(directory / 'simulator-calls.json', {'count': 3})
    bundle = prepare_bundle(store, jobs, job, tmp_path / 'retry-input')
    work = tmp_path / 'retry-work'
    receipt = execute_bundle(bundle, work)
    assert receipt['state'] == 'FAILED' and receipt['error']['code'] == '0212_COMPUTE_BUDGET_EXHAUSTED'
    assert json.loads((work / 'run/simulator-calls.json').read_text())['count'] == 3


def test_recovery_verifies_evidence_referenced_in_manifest_provenance(attempt, monkeypatch):
    store, jobs, job, _, _, _ = attempt
    def publish_fixture(private, project_id, directory, manifest, result):
        reference = private.put_artifact(project_id, b'fixture measurement', role='measurement')
        manifest.provenance['evaluation_measurements'] = reference.to_dict()
    monkeypatch.setattr('aps_app.jobs.offline_executor.publish_measurements', publish_fixture)
    run(attempt)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, 'acknowledge_publication', lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError('lost ack')))
        with pytest.raises(RuntimeError, match='lost ack'):
            collect(attempt, executor_stopped=True)
    manifest = store.open(job['project_id']).get_item(job['id'])
    reference = manifest.provenance['evaluation_measurements']
    (store.project_path(job['project_id']) / reference['relative_path']).write_bytes(b'changed evidence')
    with pytest.raises(PlannerError, match='ARTIFACT_CORRUPTED'):
        collect(attempt, executor_stopped=True)
    assert jobs.get(job['id'])['status'] == 'RUNNING'


def test_process_requires_installed_wheels_and_scrubs_environment(attempt, monkeypatch):
    import aps_app
    from aps_app.jobs.worker import supervise_job
    store, jobs, job, _, _, _ = attempt
    try:
        installed = Path(metadata.distribution('aps-app').locate_file('aps_app/__init__.py')).resolve()
    except metadata.PackageNotFoundError:
        installed = None
    if installed != Path(aps_app.__file__).resolve():
        with pytest.raises(PlannerError, match='ENVIRONMENT_NOT_INSTALLED'):
            supervise_job(store, jobs, job, executor='offline-process')
        return
    # These are intentionally invalid credentials/paths; the child must not inherit them.
    monkeypatch.setenv('APS_DATABASE_URL', 'postgresql://invalid.invalid/no-job-access')
    monkeypatch.setenv('APS_SECRET_TEST', 'must not inherit')
    monkeypatch.setenv('PYTHONPATH', '/nonexistent-checkout')
    runtime = os.environ.get('MISSION_PLANNER_SOAP_ROOT', str(Path('external/spacecraft/soap_runtime').resolve()))
    monkeypatch.setenv('MISSION_PLANNER_SOAP_ROOT', runtime)
    from aps_app.jobs import offline_process
    prepare = offline_process.prepare_process
    def inspected(*args, **kwargs):
        value = prepare(*args, **kwargs)
        assert not {'APS_DATABASE_URL', 'APS_SECRET_TEST', 'PYTHONPATH', 'MISSION_PLANNER_DATA'} & value[1].keys()
        assert value[1].get('MISSION_PLANNER_SOAP_ROOT') == runtime
        assert value[0][1] == '-I'
        return value
    monkeypatch.setattr(offline_process, 'prepare_process', inspected)
    supervise_job(store, jobs, job, executor='offline-process')
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    execution = json.loads((directory / 'execution-receipt.json').read_text())
    assert execution['process_finished'] and execution['exit_code'] == 0
    assert execution['resource_usage']['wall_time_s'] > 0
    assert execution['environment']['package_root'] == str(Path(__import__('planner').__file__).resolve().parent)
    child = subprocess.run([sys.executable, '-I', '-c',
        ('import sys; import aps_app.jobs.offline_process; import aps_app.jobs.offline_executor; '
        'assert not any(n == "sqlalchemy" or n.startswith("aps_app.db") for n in sys.modules)')],
        capture_output=True, text=True, timeout=15, check=False)
    assert child.returncode == 0, child.stderr


def test_owner_releases_only_published_staging_duplicates(attempt):
    store, jobs, job, bundle, work, ref = attempt
    run(attempt)
    # Keep the native workspace and unique data from this execution.
    scratch = work/'run'/'instrument.txt'
    scratch.write_text('measurement from this attempt')
    receipt = collect(attempt, executor_stopped=True, release_inputs=True)
    assert receipt['state'] == 'COMPLETE'
    canonical = store.project_path(job['project_id'])
    directory = canonical/'runs'/job['id']
    assert file_digest(directory/'journal.json') == json.loads((directory/'manifest.json').read_text())['journal_sha256']
    assert file_digest(directory/'output-project.json') == receipt['project_sha256']
    assert not (bundle/'artifacts'/ref.relative_path).exists()
    assert not (work/'data/projects'/job['project_id']/ref.relative_path).exists()
    assert (canonical/ref.relative_path).read_bytes() == b'fixture input'
    assert scratch.read_text() == 'measurement from this attempt'


@pytest.mark.parametrize('attempt', ['msb-journal'], indirect=True)
def test_replay_previous_offline_layout_from_canonical_inputs(attempt):
    from planner.runtime.runs.replay import replay_run

    store, jobs, job, bundle, work, ref = attempt
    source = job['project_id']
    # A previous run's journal can be an input, as in a calendar repair.
    store.upload(source, 'outside-the-snapshot.txt', b'not an input')
    run(attempt)
    collect(attempt, executor_stopped=True)
    directory = store.project_path(source)/'runs'/job['id']
    from planner.storage.local_project_store import artifact_reference
    artifacts = json.loads((directory/'manifest.json').read_bytes())['artifacts']
    previous, = [a for a in artifacts if a['role'] == 'input-msb-journal']
    assert previous == artifact_reference(ref.sha256, ref.size_bytes, role='input-msb-journal',
                                          media_type=ref.media_type).to_dict()
    # Older local collectors published the journal as an ArtifactRef; the
    # complete output snapshot lived only in the generation's private run.
    (directory/'journal.json').unlink()
    (directory/'output-project.json').unlink()
    old_attempt = directory/'attempts'/str(job['fencing_token'])
    old_attempt.mkdir(parents=True, exist_ok=True)
    work.rename(old_attempt/'work')
    source_hash = store.open(source).fingerprint()
    result = replay_run(store, source, job['id'], 'restored-run')
    assert result['failed_steps'] == [] and result['same_output'] and result['verified_nested_dispatches']
    target = store.project_path('restored-run')
    assert not (target/'files/outside-the-snapshot.txt').exists()
    assert (target/ref.relative_path).samefile(store.project_path(source)/ref.relative_path)
    assert store.open(source).fingerprint() == source_hash


if __name__ == '__main__':
    _stop_collector_at_checkpoint(*sys.argv[1:])


@pytest.mark.parametrize('failed_stage', ['setup', 'operation', 'extension'])
def test_failure_reaches_queue_with_the_same_number(attempt, monkeypatch, failed_stage):
    from aps_app.jobs import offline_executor
    store, jobs, job, bundle, work, _ = attempt

    def fail(*args, **kwargs):
        if failed_stage == 'extension':
            raise PlannerError('VENDOR_PROBE_FAILED', 'Provider error')
        raise RuntimeError('private-value')

    monkeypatch.setattr(offline_executor, 'job_planner' if failed_stage == 'setup' else 'invoke_request', fail)
    receipt = execute_bundle(bundle, work)
    assert receipt['state'] == 'FAILED'
    message = receipt['error']['message']
    code = receipt['error']['code']
    expected = {'setup': 'JOB_PREPARATION_FAILED', 'operation': 'JOB_EXECUTION_FAILED', 'extension': 'EXTERNAL_ERROR'}
    assert code and code[5:] == expected[failed_stage]
    assert message.startswith(code + ': ') and 'private-value' not in message
    if failed_stage == 'extension':
        assert 'VENDOR_PROBE_FAILED' in message
    collect(attempt, executor_stopped=True)
    assert jobs.get(job['id'])['error'] == message
    evidence = store.project_path(job['project_id']) / 'runs' / job['id'] / 'error.json'
    assert json.loads(evidence.read_bytes())['code'] == code
