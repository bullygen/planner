"""Inspector settings reuse private Git, RunScript and prepared-input publication."""

import json
import pytest

from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.jobs.offline.container_executor import ContainerExecutor
from aps_app.jobs.worker import supervise_job
from aps_app.launcher.controller import Launcher
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.store import LaunchStore
from planner.errors import PlannerError
from .test_generator_dependencies import setup
from .test_prepared_inputs import preparation, preview, adopt
from .test_scripts import ScriptRuntime

__all__ = ['preparation']


def state(service, project, ws):
    return service.generator_state(project, 'owner', ws['id'], base_revision=ws['base_revision'], object_name='world')


def test_inspector_settings_prepare_and_publish_a_new_version_through_the_same_queue(preparation, tmp_path):
    service, project, ws, _, _, _, first_job = setup(preparation)
    initial = state(service, project, ws)
    original_code = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    assert initial['data_files'] == ['catalogue.json'] and initial['output_name'] == 'project'
    assert initial['execution_editable'] and initial['full_edit']
    assert set(initial['configuration']['files']) == {'aps-project.json', 'prepare.py', 'catalogue.json'}
    execution = initial['execution'] | {'seed': 8, 'environment': {'APS_USER_GAIN': '4'}}
    args = dict(version=ws['version'], base_revision=ws['base_revision'], object_name='world', execution=execution, request_key='settings')
    changed = service.patch_generator(project, 'owner', ws['id'], **args)
    assert changed['status'] == 'saved', changed
    assert service.patch_generator(project, 'owner', ws['id'], **args) == changed
    assert service.read_file(project, 'owner', ws['id'], 'prepare.py')['text'] == original_code
    assert service.projects.read(project, 'work', 'owner')['project']['items']['world']['data']['value'] == 15.
    current = service.read(project, 'owner', ws['id'])
    code = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    description = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    description['sections']['program']['inputs']['world']['entity'] = 'world-v2'
    service.save(project, 'owner', ws['id'], version=current['version'], changes={
        'prepare.py': code.replace("'world'", "'world-v2'"), 'aps-project.json': json.dumps(description)}, request_key='new-name')
    current = service.read(project, 'owner', ws['id']); recipe = state(service, project, current)
    assert recipe['configuration']['environment'] == {'APS_USER_GAIN': '4'} and recipe['configuration']['seed'] == 8
    applied = service.apply_script(project, 'owner', ws['id'], version=recipe['version'], base_revision=recipe['base_revision'],
        name='inspector-preparation', configuration=recipe['configuration'], request_key='freeze')
    assert applied['status'] == 'accepted', applied
    queued = service.submit_script(project, 'owner', ws['id'], version=applied['workspace_version'], script_request=applied['script_request'],
        budget={'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 20., 'cpu_time_s': 20.},
        environment={'id': 'scripts', 'revision': 1}, request_key='run')
    job = service.projects.jobs.claim(job_id=queued['job_id'], pool_id='scripts', executor='podman')
    environment = EnvironmentStore(service.database).select('scripts', 1)[1]
    policy = LaunchPolicy({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'inspector-volumes'),
        'images': {environment['digest']: environment['image_ref']}, 'profiles': {'cpu': {'cpu_count': 1,
            'rss_bytes': 512 * 1024**2, 'pids': 128, 'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}})
    executor = ContainerExecutor(Launcher(policy, LaunchStore(tmp_path / 'inspector-launcher'), ScriptRuntime(), b'fixture-key' * 4), profile_id='cpu')
    supervise_job(service.projects.store, service.projects.jobs, job, executor='podman', container_executor=executor)
    assert service.projects.jobs.get(job['id'])['status'] == 'COMPLETE'
    current = service.read(project, 'owner', ws['id'])
    accepted = adopt(service, project, current, preview(service, project, current, job['id'], 'second-preview'), 'second-adopt')
    assert accepted['status'] == 'accepted', accepted
    items = service.projects.read(project, 'work', 'owner')['project']['items']
    assert items['world']['data'] == {'value': 15., 'seed': 7}
    assert items['world-v2']['data'] == {'value': 17., 'seed': 8}
    assert service.projects.read_preparation(project, 'work', 'owner', object_name='world')['job_id'] == first_job
    assert service.projects.read_preparation(project, 'work', 'owner', object_name='world-v2')['execution'] == execution


def test_generator_view_does_not_rehash_the_original_scientific_job_inputs(preparation, monkeypatch):
    service, project, ws, _, _, _, _ = setup(preparation)
    monkeypatch.setattr(service.projects.jobs, 'read_request', lambda *_: pytest.fail('form reverified a scientific job'))
    assert state(service, project, ws)['execution']['seed'] == 7


def test_invalid_and_stale_settings_keep_source_and_request_drafts(preparation):
    service, project, ws, _, _, _, _ = setup(preparation)
    before = service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text']
    initial = state(service, project, ws)
    kwargs = dict(version=ws['version'], base_revision=ws['base_revision'], object_name='world',
        execution=initial['execution'] | {'seed': -1}, request_key='invalid')
    rejected = service.patch_generator(project, 'owner', ws['id'], **kwargs)
    assert rejected['status'] == 'invalid' and rejected['code'] == '1185_SCRIPT_POLICY_INVALID'
    assert service.draft(project, 'owner', ws['id'], rejected['request_id'])['payload']['execution']['seed'] == -1
    assert service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'] == before
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'notes.txt': 'another edit'}, request_key='other')
    conflict = service.patch_generator(project, 'owner', ws['id'], **{**kwargs, 'execution': initial['execution'], 'request_key': 'stale'})
    assert conflict['status'] == 'conflict' and conflict['code'] == '1645_WORKSPACE_CONFLICT'
    current = service.read(project, 'owner', ws['id'])
    private = service.projects.store.put_artifact(project, b'unpublished input')
    forbidden = service.patch_generator(project, 'owner', ws['id'], **{**kwargs, 'version': current['version'],
        'execution': initial['execution'] | {'inputs': {'private': private.to_dict()}}, 'request_key': 'private'})
    assert forbidden['code'] == '1176_SCRIPT_INPUT_FORBIDDEN'


def test_renaming_declared_source_files_does_not_restore_obsolete_bundle_paths(preparation):
    service, project, ws, description, _, _, _ = setup(preparation)
    code = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    description['entrypoint'] = 'builder.py:main'
    description['sections']['program']['symbol'] = 'builder.py:run_experiment'
    description['generators']['world']['entrypoint'] = 'builder.py'
    description['generators']['world']['files'] = ['builder.py']
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={
        'prepare.py': None, 'builder.py': code, 'aps-project.json': json.dumps(description)}, request_key='rename-source')
    current = service.read(project, 'owner', ws['id'])
    recipe = state(service, project, current)
    assert recipe['configuration']['entrypoint'] == 'builder.py'
    assert set(recipe['configuration']['files']) == {'builder.py', 'catalogue.json', 'aps-project.json'}


def test_partial_editor_cannot_change_whole_generator_execution_or_read_anothers_workspace(preparation):
    service, project, ws, _, _, _, _ = setup(preparation)
    service.projects.set_member(project, 'owner', 'specialist', role='editor', write_paths=['/items/world'])
    service.projects.fork(project, ws['base_revision'], 'specialist-work', 'specialist')
    owned = service.create(project, 'specialist-work', 'specialist', revision=ws['base_revision'], graph_name='', prepared_object='world')
    recipe = service.generator_state(project, 'specialist', owned['id'], base_revision=ws['base_revision'], object_name='world')
    assert not recipe['execution_editable'] and not recipe['full_edit']
    rejected = service.patch_generator(project, 'specialist', owned['id'], version=owned['version'], base_revision=ws['base_revision'],
        object_name='world', execution=recipe['execution'] | {'seed': 9}, request_key='forbidden')
    assert rejected['code'] == '0942_PROJECT_FORBIDDEN'
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.generator_state(project, 'specialist', ws['id'], base_revision=ws['base_revision'], object_name='world')
