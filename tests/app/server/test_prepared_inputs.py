"""Real RunScript child -> checked configurations; container transport is a fixture."""

import pytest

from aps_app.adapters.web.api import check_server_input_paths
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.projects.code.preparation.outputs import FORMAT, SCHEMA
from aps_app.jobs.offline.container_executor import ContainerExecutor
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import supervise_job
from aps_app.launcher.controller import Launcher
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.store import LaunchStore
from aps_app.projects.service import ProjectService
from aps_app.scripts.operation import application_plugin
from aps_app.workspaces.service import Workspaces
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore
from .test_scripts import ScriptRuntime


def project_source(description, body):
    return f'PROJECT_CODE = {description!r}\n' + body


def output_program(body, binding_expression='{}', collections_expression='{}'):
    return body + f"\nPath(ctx['outputs']['project']).write_text(json.dumps({{'format_id': {FORMAT!r}, 'entities': entities, 'bindings': {binding_expression}, 'collections': {collections_expression}}}))\n"


@pytest.fixture
def preparation(database, tmp_path, monkeypatch):
    from planner.runtime import extensions
    from aps_app.jobs.offline import isolation
    installed_plugins = extensions.installed_plugins
    plugin = application_plugin()
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: (plugin,))
    monkeypatch.setattr(isolation, 'validate_container', lambda *_: None)
    store = ProjectStore(tmp_path / 'data')
    jobs = JobManager(store, plugins=(plugin,), queue_store=SQLQueueStore(database))
    projects = ProjectService(database, store, jobs=jobs, plugins=(plugin,))
    created = projects.create('owner'); project = created['project_id']
    projects.fork(project, created['revision'], 'work', 'owner')
    service = Workspaces(projects)
    ws = service.create(project, 'work', 'owner', revision=created['revision'], graph_name='')
    with MissionPlanner(MissionProject(name='environment'), plugins=(plugin,)) as planner:
        manifest = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'a' * 64)
    EnvironmentStore(database).publish('scripts', manifest)
    jobs.queue.resources.configure_pool('scripts', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1}, executor='podman')
    policy = LaunchPolicy({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'volumes'),
        'images': {manifest['digest']: manifest['image_ref']}, 'profiles': {'cpu': {'cpu_count': 1,
            'rss_bytes': 512 * 1024**2, 'pids': 128, 'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}})
    serial = 0
    def produce(entities=None, extra='', *, program=None, extra_files=None, binding_expression='{}', collections_expression='{}', entrypoint='prepare.py',
                script_inputs=None, base_revision=None):
        nonlocal serial
        serial += 1
        current = service.read(project, 'owner', ws['id'])
        body = '''import json, os
from pathlib import Path
from planner.domain import DataProduct
def build_world():
    return DataProduct(name='world', format_id='fixture-world', data={'width_m': 1.5})
def build_goals():
    return [{'id': f'goal-{index}', 'description': 'generated in user Python'} for index in range(3)]
ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
entities = [build_world().to_dict(), DataProduct(name='program', format_id='fixture-program', data={'goals': build_goals()}).to_dict()]
'''
        if program is not None:
            body = program
        if entities is not None:
            body += 'entities = ' + repr(entities) + '\n'
        body = output_program(body + extra, binding_expression, collections_expression)
        files = {entrypoint: body, **(extra_files or {})}
        saved = service.save(project, 'owner', ws['id'], version=current['version'], changes=files, request_key=f'save-{serial}')
        config = {'files': list(files), 'entrypoint': entrypoint, 'argv': [], 'environment': {}, 'inputs': {},
            'outputs': {'project': {'path': 'prepared.json', 'media_type': 'application/json', 'max_bytes': 65536, 'json_schema': SCHEMA}},
            'seed': 7, 'network': 'none', 'disk_bytes': 8 * 1024**2, 'log_bytes': 4096}
        if script_inputs:
            assert not set(script_inputs) - {'argv', 'environment', 'inputs', 'seed'}
            config.update(script_inputs)
        accepted = service.apply_script(project, 'owner', ws['id'], version=saved['version'], base_revision=base_revision or current['base_revision'],
            name=f'prepare-{serial}', configuration=config, request_key=f'apply-{serial}')
        assert accepted['status'] == 'accepted', accepted
        queued = service.submit_script(project, 'owner', ws['id'], version=accepted['workspace_version'], script_request=accepted['script_request'],
            budget={'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 20., 'cpu_time_s': 20.},
            environment={'id': 'scripts', 'revision': 1}, request_key=f'run-{serial}')
        execute(queued['job_id'])
        return service.read(project, 'owner', ws['id']), queued['job_id']

    def execute(job_id):
        job = jobs.claim(job_id=job_id, pool_id='scripts', executor='podman')
        executor = ContainerExecutor(Launcher(policy, LaunchStore(tmp_path / ('launcher-' + job_id)),
            ScriptRuntime(), b'fixture-key' * 4), profile_id='cpu')
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
        assert jobs.get(job['id'])['status'] == 'COMPLETE', jobs.get(job['id'])
    produce.execute = execute
    # A real process worker discovers the installed provider set, not this
    # fixture's in-process RunScript-only registry.
    produce.installed_plugins = installed_plugins
    return service, project, ws, produce


def preview(service, project, ws, job, key='preview'):
    return service.preparation_preview(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        job_id=job, output_name='project', request_key=key, source_guard=check_server_input_paths)


def adopt(service, project, ws, value, key='adopt'):
    return service.preparation_apply(project, 'owner', ws['id'], value['request_id'], version=ws['version'],
        request_key=key, source_guard=check_server_input_paths)


def test_generated_world_and_goals_publish_together_with_pinned_origin(preparation):
    service, project, _, produce = preparation
    ws, job = produce(); old = service.projects.read(project, 'work', 'owner')
    value = preview(service, project, ws, job)
    assert value['status'] == 'ready' and value['validated'] is False
    assert [row['name'] for row in value['entities']] == ['world', 'program']
    assert service.projects.read(project, 'work', 'owner')['revision'] == old['revision']
    result = adopt(service, project, ws, value)
    assert result['status'] == 'accepted', result
    assert adopt(service, project, ws, value) == result
    current = service.projects.read(project, 'work', 'owner')
    assert current['project']['items']['world']['data']['width_m'] == 1.5
    assert len(current['project']['items']['program']['data']['goals']) == 3
    origin = service.projects.read_preparation(project, 'work', 'owner', object_name='world')
    assert origin['job_id'] == job and origin['status'] == 'prepared_snapshot'
    assert origin['scientific_validation'] == 'not_performed'
    assert 'world' not in service.projects.read(project, 'work', 'owner', revision=old['revision'])['project']['items']

    updated = service.read(project, 'owner', ws['id'])
    again = preview(service, project, updated, job, 'again')
    assert [(row['name'], row['state']) for row in again['entities']] == [('world', 'unchanged'), ('program', 'unchanged')]
    reused = adopt(service, project, updated, again, 'again-apply')
    assert reused['status'] == 'accepted' and reused['request_id'] != result['request_id'], reused
    original = service.projects.read(project, 'work', 'owner', revision=result['revision'])
    latest = service.projects.read(project, 'work', 'owner')
    for name in ('world', 'program'):
        assert original['project']['items'][name] == current['project']['items'][name] == latest['project']['items'][name]

    service.projects.fork(project, result['revision'], 'copy', 'owner')
    assert service.projects.read_preparation(project, 'copy', 'owner', object_name='world')['job_id'] == job


def test_name_conflict_preserves_all_old_objects_and_preview(preparation):
    service, project, _, produce = preparation
    ws, job = produce(); assert adopt(service, project, ws, preview(service, project, ws, job))['status'] == 'accepted'
    entities = [DataProduct(name='first-new', format_id='fixture', data={}).to_dict(),
                DataProduct(name='world', format_id='fixture-world', data={'width_m': 99.}).to_dict()]
    ws, job = produce(entities); value = preview(service, project, ws, job, 'conflict')
    assert value['status'] == 'conflicted'
    result = adopt(service, project, ws, value, 'conflict-apply')
    assert result['code'] == '0922_PREPARATION_NAME_CONFLICT'
    current = service.projects.read(project, 'work', 'owner')
    assert 'first-new' not in current['project']['items'] and current['project']['items']['world']['data']['width_m'] == 1.5
    assert service.preparation_document(project, 'owner', ws['id'], value['request_id'])['entities'] == entities


def test_invalid_later_configuration_does_not_publish_an_earlier_valid_one(preparation):
    service, project, _, produce = preparation
    entities = [DataProduct(name='first-new', format_id='fixture', data={}).to_dict(),
                DataProduct(name='invalid', format_id='fixture', data={}, provenance={'input_form': 'missing-form'}).to_dict()]
    ws, job = produce(entities); value = preview(service, project, ws, job)
    result = adopt(service, project, ws, value)
    assert result['status'] == 'invalid', result
    assert 'first-new' not in service.projects.read(project, 'work', 'owner')['project']['items']


def test_changed_code_and_foreign_workspace_are_rejected(preparation):
    service, project, _, produce = preparation
    ws, job = produce()
    service.projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.preparation_preview(project, 'other', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
            job_id=job, output_name='project', request_key='other', source_guard=check_server_input_paths)
    from unittest.mock import patch
    with patch.object(service.projects, '_snapshot', wraps=service.projects._snapshot) as snapshots:
        value = preview(service, project, ws, job)
        assert snapshots.call_count == 1  # The job and the workspace refer to the same immutable revision.
    assert service.draft(project, 'owner', ws['id'], value['request_id'])['response'] == value
    other = service.create(project, 'work', 'other', revision=ws['base_revision'], graph_name='')
    for read in (service.draft, service.preparation_document):
        with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
            read(project, 'other', ws['id'], value['request_id'])
        with pytest.raises(PlannerError, match='DRAFT_NOT_FOUND'):
            read(project, 'other', other['id'], value['request_id'])
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'prepare.py': '# changed'}, request_key='later')
    assert adopt(service, project, ws, value)['code'] == '1645_WORKSPACE_CONFLICT'
    current = service.read(project, 'owner', ws['id'])
    with pytest.raises(PlannerError, match='PREPARATION_STALE'):
        preview(service, project, current, job, 'stale')


def test_unpublished_artifact_is_not_authorized_by_python_output(preparation):
    service, project, _, produce = preparation
    private = service.projects.store.put_artifact(project, b'not published in input revision')
    entity = DataProduct(name='borrowed', format_id='fixture', artifacts={'data': private}).to_dict()
    ws, job = produce([entity])
    with pytest.raises(PlannerError, match='PREPARATION_ARTIFACT_FORBIDDEN'):
        preview(service, project, ws, job)


def test_source_program_cannot_claim_computed_result_types(preparation):
    service, project, _, produce = preparation
    ws, job = produce([{'type': 'ScienceEvaluation', 'name': 'fake-science'}])
    with pytest.raises(PlannerError, match='CONFIG_TYPE_FORBIDDEN'):
        preview(service, project, ws, job)


def test_branch_change_after_preview_requires_a_new_review(preparation):
    service, project, _, produce = preparation
    ws, job = produce(); value = preview(service, project, ws, job)
    changed = service.projects.configure(project, 'work', 'owner', base_revision=ws['base_revision'],
        entity=DataProduct(name='concurrent', format_id='fixture', data={}).to_dict())
    assert changed['status'] == 'accepted'
    assert adopt(service, project, ws, value)['code'] == '1061_REVISION_CONFLICT'
    assert 'world' not in service.projects.read(project, 'work', 'owner')['project']['items']


def test_receipt_failure_rolls_back_all_configuration_publication(preparation, monkeypatch):
    service, project, _, produce = preparation
    ws, job = produce(); value = preview(service, project, ws, job)
    finish = service._finish
    def crash(connection, record, response):
        finish(connection, record, response)
        if response['status'] == 'accepted': raise OSError('injected adoption failure')
        return response
    monkeypatch.setattr(service, '_finish', crash)
    with pytest.raises(OSError, match='injected adoption failure'):
        adopt(service, project, ws, value)
    assert service.projects.read(project, 'work', 'owner')['revision'] == ws['base_revision']
    assert service.read(project, 'owner', ws['id'])['version'] == ws['version']
    monkeypatch.setattr(service, '_finish', finish)
    assert adopt(service, project, ws, value)['status'] == 'accepted'
