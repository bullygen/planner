"""A whole user file is preserved while its owned region uses normal revisions."""

import json
from copy import deepcopy

import pytest
from aps_app.adapters.web.api import check_server_input_paths

from planner.errors import PlannerError

from .test_workspaces import workspace

__all__ = ['workspace']


def sources():
    text = '''# This whole file belongs to the user.
def build_world():
    return expensive_builder_that_must_not_run()

def run_experiment(planner, project):
    item = project.get_item('input')
    # aps:region preparation v2
    # aps:node data
    values = planner.inspect(item, get='data')
    # aps:node label
    label = planner.inspect(item, get='name')
    # aps:end preparation
    return user_analysis(values, label)

def main():
    raise RuntimeError('Not executed by saving a file')
'''
    manifest = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
        'world': {'symbol': 'main.py:build_world', 'projection': 'snapshot'},
        'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions', 'graph_name': 'region-graph',
            'planner_parameter': 'planner', 'project_parameter': 'project', 'inputs': {'item': {'entity': 'input'}}}}}
    return {'main.py': text, 'aps-project.json': json.dumps(manifest)}


def apply(service, project, ws, *, version=2, name='region-graph', key='apply'):
    return service.apply(project, 'owner', ws['id'], version=version, base_revision=ws['base_revision'],
        graph_name=name, bindings={}, request_key=key, source_guard=check_server_input_paths)


def test_whole_file_apply_and_graph_edit_share_the_existing_publication_boundary(workspace):
    service, project, ws = workspace
    files = sources()
    service.save(project, 'owner', ws['id'], version=1, changes=files, request_key='files')
    checked = service.validate(project, 'owner', ws['id'], version=2, base_revision=ws['base_revision'],
        bindings={}, source_guard=check_server_input_paths)
    assert checked['source_path'] == 'main.py' and checked['scope'] == 'selected_function_region'
    assert checked['bindings'] == {'item': 'input'}
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted', accepted
    assert apply(service, project, ws) == accepted
    source = service.projects.read_source(project, 'work', 'owner', object_name='region-graph')
    assert source['source_text'] == files['main.py'] and source['files']['main.py'] == files['main.py']
    assert source['workspace']['source_hash'] == source['bundle_hash']
    assert service.projects.read_bindings(project, 'work', 'owner', object_name='region-graph',
        revision=accepted['revision'])['bindings'] == {'item': 'input'}
    service.projects.set_member(project, 'owner', 'graph-reader', role='reader', read_paths=['/items/region-graph'])
    assert service.projects.read_bindings(project, 'work', 'graph-reader', object_name='region-graph')['bindings'] == {}
    changed = deepcopy(source['entity']); changed['name'] = 'changed'; changed['steps']['label']['attributes']['get'] = 'type'
    edited = service.projects.configure(project, 'work', 'owner', base_revision=accepted['revision'],
        entity=changed, source_origin='region-graph')
    assert edited['status'] == 'accepted', edited
    copy = service.projects.read_source(project, 'work', 'owner', object_name='changed')
    assert "get='type'" in copy['source_text'] and 'expensive_builder_that_must_not_run' in copy['source_text']
    assert copy['source_text'].endswith("    raise RuntimeError('Not executed by saving a file')\n")
    assert service.projects.read_source(project, 'work', 'owner', object_name='region-graph')['source_text'] == files['main.py']


def test_invalid_region_keeps_private_git_snapshot_and_durable_request(workspace):
    service, project, ws = workspace
    files = sources(); files['main.py'] = files['main.py'].replace('planner.inspect(item,', 'arbitrary_code(item,')
    service.save(project, 'owner', ws['id'], version=1, changes=files, request_key='files')
    failed = apply(service, project, ws)
    assert failed['status'] == 'invalid' and failed['code_commit']
    assert apply(service, project, ws) == failed
    assert service.draft(project, 'owner', ws['id'], failed['request_id'])['status'] == 'invalid'
    assert service.projects.read(project, 'work', 'owner')['revision'] == ws['base_revision']
    assert service.read_file(project, 'owner', ws['id'], 'main.py')['text'] == files['main.py']


def test_full_project_source_requires_full_read_and_exact_manifest_bindings(workspace):
    service, project, ws = workspace
    service.save(project, 'owner', ws['id'], version=1, changes=sources(), request_key='files')
    with pytest.raises(PlannerError, match='SOURCE_BINDINGS_MISMATCH'):
        service.validate(project, 'owner', ws['id'], version=2, base_revision=ws['base_revision'],
            bindings={'item': 'something-else'}, source_guard=check_server_input_paths)
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted'
    service.projects.set_member(project, 'owner', 'limited', role='reader', read_paths=['/items/region-graph'], write_paths=[])
    assert 'region-graph' in service.projects.read(project, 'work', 'limited')['project']['items']
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.projects.read_source(project, 'work', 'limited', object_name='region-graph')


def test_new_workspace_preserves_multifile_source_and_graph_patches(workspace):
    service, project, ws = workspace
    files = sources()
    manifest = json.loads(files['aps-project.json'])
    manifest['sections']['analysis'] = {'symbol': 'analysis.py:analyze', 'projection': 'opaque'}
    files['aps-project.json'] = json.dumps(manifest)
    files['analysis.py'] = '# Private user calculations\ndef analyze():\n    raise RuntimeError("do not run")\n'
    service.save(project, 'owner', ws['id'], version=1,
        changes={**files, 'private-note.py': '# not published'}, request_key='files')
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted', accepted
    source = service.projects.read_source(project, 'work', 'owner', object_name='region-graph')
    changed = deepcopy(source['entity']); changed['name'] = 'copy'
    changed['steps']['label']['attributes']['get'] = 'type'
    edited = service.projects.configure(project, 'work', 'owner', base_revision=accepted['revision'],
        entity=changed, source_origin='region-graph')
    assert edited['status'] == 'accepted', edited
    service.projects.fork(project, edited['revision'], 'copy-branch', 'owner')
    clone = service.create(project, 'copy-branch', 'owner', revision=edited['revision'], graph_name='copy')
    assert set(clone['files']) == {'main.py', 'analysis.py', 'aps-project.json'}
    assert clone['project_manifest'] == 'aps-project.json'
    assert "get='type'" in service.read_file(project, 'owner', clone['id'], 'main.py')['text']
    assert service.read_file(project, 'owner', clone['id'], 'analysis.py')['text'] == files['analysis.py']
    checked = service.validate(project, 'owner', clone['id'], version=1, base_revision=edited['revision'],
        bindings={}, source_guard=check_server_input_paths)
    assert checked['projection_hash'] == clone['applied_source_hash']


def test_project_region_runs_in_existing_worker_with_pinned_bundle(workspace, monkeypatch):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue_store import SQLQueueStore
    from aps_app.jobs.worker import run_worker
    from planner.domain import ArtifactRef

    service, project, ws = workspace
    service.projects.jobs = JobManager(service.projects.store, queue_store=SQLQueueStore(service.database))
    monkeypatch.setenv('APS_DATABASE_URL', service.database.engine.url.render_as_string(hide_password=False))
    saved = service.save(project, 'owner', ws['id'], version=1, changes=sources(), request_key='files')
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted', accepted
    args = {'version': accepted['workspace_version'], 'bindings': {}, 'budget': None, 'environment': None, 'request_key': 'run'}
    with pytest.raises(PlannerError, match='SOURCE_BINDINGS_MISMATCH'):
        service.submit(project, 'owner', ws['id'], **{**args, 'bindings': {'item': 'other'}})
    job = service.submit(project, 'owner', ws['id'], **args)
    assert service.submit(project, 'owner', ws['id'], **args)['job_id'] == job['job_id']
    changed = sources()['main.py'].replace('expensive_builder_that_must_not_run', 'changed_builder')
    later = service.save(project, 'owner', ws['id'], version=args['version'], changes={'main.py': changed}, request_key='later')
    assert service.submit(project, 'owner', ws['id'], **args)['job_id'] == job['job_id']
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        service.submit(project, 'owner', ws['id'], **{**args, 'version': later['version'], 'request_key': 'new'})
    run_worker(service.projects.store.root, once=True, job_id=job['job_id'])
    result = service.job(project, 'owner', ws['id'], job['job_id'], result=True)
    assert result['result']['data']['steps']['data']['output']['value'] == {'value': 7}
    assert result['result']['data']['steps']['label']['output']['value'] == 'input'
    context = result['manifest']['provenance']['experiment_revision']['workspace']
    assert context['code_commit'] == saved['code_commit']
    bundle = json.loads(service.projects.store.read_artifact(project, ArtifactRef.from_dict(context['source_ref'])))
    assert bundle['files']['main.py'] == sources()['main.py']
    assert context['source_hash'] == bundle['bundle_hash']
