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
        'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions', 'graph_name': 'graph',
            'planner_parameter': 'planner', 'project_parameter': 'project', 'inputs': {'item': {'entity': 'input'}}}}}
    return {'main.py': text, 'aps-project.json': json.dumps(manifest)}


def apply(service, project, ws, *, version=2, name='graph', key='apply'):
    return service.apply(project, 'owner', ws['id'], version=version, base_revision=ws['base_revision'],
        graph_name=name, bindings={}, request_key=key, source_guard=check_server_input_paths)


def test_whole_file_apply_and_graph_edit_share_the_existing_publication_boundary(workspace):
    service, project, ws = workspace
    files = sources()
    service.save(project, 'owner', ws['id'], version=1, changes=files, request_key='files')
    from unittest.mock import patch
    from aps_app.projects.code import project_manifest
    with patch.object(project_manifest, 'validate_generators', wraps=project_manifest.validate_generators) as checks:
        checked = service.validate(project, 'owner', ws['id'], version=2, base_revision=ws['base_revision'],
            bindings={}, source_guard=check_server_input_paths)
        assert checks.call_count <= 2  # Workspace and independent parser boundary.
    assert checked['source_path'] == 'main.py' and checked['scope'] == 'selected_function_region'
    assert checked['bindings'] == {'item': 'input'}
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted', accepted
    assert apply(service, project, ws) == accepted
    source = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    assert source['source_text'] == files['main.py'] and source['files']['main.py'] == files['main.py']
    assert source['workspace']['source_hash'] == source['bundle_hash']
    assert service.projects.read_bindings(project, 'work', 'owner', object_name='graph',
        revision=accepted['revision'])['bindings'] == {'item': 'input'}
    service.projects.set_member(project, 'owner', 'graph-reader', role='reader', read_paths=['/items/graph'])
    assert service.projects.read_bindings(project, 'work', 'graph-reader', object_name='graph')['bindings'] == {}
    changed = deepcopy(source['entity'])
    changed['steps']['label']['attributes']['get'] = 'type'
    edited = service.projects.configure(project, 'work', 'owner', base_revision=accepted['revision'],
        entity=changed, source_origin='graph')
    assert edited['status'] == 'accepted', edited
    updated = service.projects.read_source(project, 'work', 'owner', revision=edited['revision'], object_name='graph')
    assert "get='type'" in updated['source_text'] and 'expensive_builder_that_must_not_run' in updated['source_text']
    assert updated['source_text'].endswith("    raise RuntimeError('Not executed by saving a file')\n")
    prior = service.projects.read_source(project, 'work', 'owner', revision=accepted['revision'], object_name='graph')
    assert prior['source_text'] == files['main.py']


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
    service.projects.set_member(project, 'owner', 'limited', role='reader', read_paths=['/items/graph'], write_paths=[])
    assert 'graph' in service.projects.read(project, 'work', 'limited')['project']['items']
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.projects.read_source(project, 'work', 'limited', object_name='graph')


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
    source = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    changed = deepcopy(source['entity'])
    changed['steps']['label']['attributes']['get'] = 'type'
    edited = service.projects.configure(project, 'work', 'owner', base_revision=accepted['revision'],
        entity=changed, source_origin='graph')
    assert edited['status'] == 'accepted', edited
    service.projects.fork(project, edited['revision'], 'copy-branch', 'owner')
    clone = service.create(project, 'copy-branch', 'owner', revision=edited['revision'], graph_name='graph')
    assert set(clone['files']) == {'main.py', 'analysis.py', 'aps-project.json'}
    assert clone['project_manifest'] == 'aps-project.json'
    assert "get='type'" in service.read_file(project, 'owner', clone['id'], 'main.py')['text']
    assert service.read_file(project, 'owner', clone['id'], 'analysis.py')['text'] == files['analysis.py']
    checked = service.validate(project, 'owner', clone['id'], version=1, base_revision=edited['revision'],
        bindings={}, source_guard=check_server_input_paths)
    assert checked['projection_hash'] == clone['applied_source_hash']


def test_project_region_runs_in_existing_worker_with_pinned_bundle(workspace, monkeypatch):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue.store import SQLQueueStore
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


def test_single_file_project_exports_changed_input_and_reopens_in_git(workspace):
    from aps_app.projects.code.embedded import declaration
    from aps_app.projects.code.preparation.input_versions import read

    service, project, ws = workspace
    files = sources()
    description = json.loads(files['aps-project.json'])
    description['sections']['project'] = {'symbol': 'main.py:build_world', 'projection': 'snapshot', 'versions': 'VERSIONS'}
    description['sections']['program']['region'] = 'preparation'
    text = 'PROJECT_CODE = ' + repr(description) + '\nVERSIONS = {}\n' + files['main.py']
    saved = service.save(project, 'owner', ws['id'], version=1, changes={'main.py': text}, request_key='single')
    assert saved['status'] == 'saved', saved
    assert json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text']) == description
    first = apply(service, project, ws)
    assert first['status'] == 'accepted'
    item = {'type': 'DataProduct', 'name': 'other-input', 'format_id': 'values-1.0', 'data': {'value': 19}}
    version = service.projects.configure(project, 'work', 'owner', base_revision=first['revision'], entity=item)
    assert version['status'] == 'accepted'
    origin = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    graph = deepcopy(origin['entity'])
    updated = service.projects.configure(project, 'work', 'owner', base_revision=version['revision'],
        entity=graph, source_origin='graph', bindings={'item':'other-input'})
    assert updated['status'] == 'accepted', updated
    published = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    assert declaration(published['source_text'])[3] == published['manifest']
    assert 'other-input' in read(published['manifest'], published['files'])[-1]
    service.projects.fork(project, updated['revision'], 'board', 'owner')
    clone = service.create(project, 'board', 'owner', revision=updated['revision'], graph_name='graph')
    draft = service.read_file(project, 'owner', clone['id'], 'main.py')['text']
    assert "project.get_item('other-input')" in draft
    # A Python-only physical change cannot claim to be the earlier accepted snapshot.
    changed = draft.replace("19", "20", 1)
    assert draft != changed
    service.save(project, 'owner', clone['id'], version=1, changes={'main.py':changed}, request_key='physics')
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'):
        service.validate(project, 'owner', clone['id'], version=2, base_revision=updated['revision'],
                         bindings={}, source_guard=check_server_input_paths)



def test_version_parameter_in_another_file_rebinds_only_its_owned_generator_output(workspace):
    service, project, ws = workspace
    files = sources()
    desc = json.loads(files['aps-project.json'])
    desc['parameters'] = {'version': {'symbol':'names.py:version', 'title':'Версия',
                          'targets':[{'binding':'generated_world','path':['name']}]}}
    desc['generators'] = {'world': {'entrypoint':'main.py','files':['main.py','names.py'],'parameters':['version']}}
    desc['sections']['program']['inputs']['item']['prepared'] = {'generator':'world','binding':'generated_world'}
    desc['sections']['goals'] = {'symbol':'main.py:build_world','projection':'collection',
                               'target':{'entity':'input','path':'/data/observations','id_field':'id'}}
    files['aps-project.json'] = json.dumps(desc)
    files['main.py'] = 'PROJECT_CODE = '+repr(desc)+'\n'+files['main.py']+"\ncaption = 'input'  # free Python\n"
    files['names.py'] = "def version():\n    # aps:parameter version\n    name = 'input'  # chosen name\n    return name\n"
    first = service.save(project,'owner',ws['id'],version=1,changes=files,request_key='first')
    assert first['status']=='saved'
    changed = files['names.py'].replace("'input'", "'new-input'")
    saved = service.save(project,'owner',ws['id'],version=first['version'],changes={'names.py':changed},request_key='rename')
    assert set(saved['synchronized_files'])=={'aps-project.json','main.py'}
    read = lambda name: service.read_file(project,'owner',ws['id'],name)['text']
    accepted = json.loads(read('aps-project.json'))
    assert accepted['sections']['goals']['target']['entity']=='new-input'
    assert accepted['sections']['program']['inputs']['item']['entity']=='new-input'
    from aps_app.projects.code.embedded import declaration
    assert declaration(read('main.py'))[3]==accepted
    assert "project.get_item('new-input')" in read('main.py') and "caption = 'input'  # free Python" in read('main.py')
    assert read('names.py')==changed
    explicit=read('main.py').replace("get_item('new-input')","get_item('manual')")
    service.save(project,'owner',ws['id'],version=saved['version'],changes={'main.py':explicit,
                 'names.py':changed.replace("'new-input'", "'different'")},request_key='manual')
    assert json.loads(read('aps-project.json'))['sections']['program']['inputs']['item']['entity']=='manual'


def test_lookup_edit_updates_embedded_and_sidecar_in_the_same_git_version(workspace):
    service, project, ws = workspace
    files = sources()
    description = json.loads(files['aps-project.json'])
    text = 'PROJECT_CODE = ' + repr(description) + '\n' + files['main.py']
    service.save(project, 'owner', ws['id'], version=1, changes={'main.py':text}, request_key='copy')
    edited = text.replace("get_item('input')", "get_item('different')")
    result = service.save(project, 'owner', ws['id'], version=2, changes={'main.py':edited}, request_key='edit')
    assert result['status'] == 'saved'
    assert set(result['synchronized_files']) == {'main.py', 'aps-project.json'}
    assert service.save(project, 'owner', ws['id'], version=2, changes={'main.py':edited}, request_key='edit') == result
    from aps_app.projects.code.embedded import declaration
    code = service.read_file(project, 'owner', ws['id'], 'main.py')['text']
    sidecar = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    assert declaration(code)[3] == sidecar
    assert sidecar['sections']['program']['inputs']['item']['entity'] == 'different'


def test_ide_first_publication_commits_corresponding_declaration(workspace):
    from aps_app.projects.code.embedded import declaration
    service, project, _ = workspace
    base = service.projects.read(project, 'main', 'owner')['revision']
    branch = 'first-computation'
    service.projects.fork(project, base, branch, 'owner')
    entity = {'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 7}}
    revision = service.projects.configure(project, branch, 'owner', base_revision=base, entity=entity)['revision']
    ws = service.create(project, branch, 'owner', revision=revision, graph_name='')
    files = sources()
    desc = json.loads(files['aps-project.json'])
    text = 'PROJECT_CODE = ' + repr(desc) + '\n' + files['main.py']
    service.save(project, 'owner', ws['id'], version=1, changes={'main.py':text}, request_key='tutorial')
    accepted = apply(service, project, ws, name='renamed')
    assert accepted['status'] == 'accepted'
    code = service.read_file(project, 'owner', ws['id'], 'main.py')['text']
    assert declaration(code)[3]['sections']['program']['graph_name'] == 'renamed'
    checked = service.validate(project, 'owner', ws['id'], version=accepted['workspace_version'],
                               base_revision=accepted['revision'], bindings={}, source_guard=check_server_input_paths)
    assert checked['projection_hash'] == service.read(project, 'owner', ws['id'])['applied_source_hash']


def test_json_derived_version_preserves_unchanged_scientific_numbers(workspace):
    service, project, ws = workspace
    original = {'type':'DataProduct','format_id':'scientific-controls','name':'calibration',
                'data':{'stations':[{'id':'a','gain':1.0},{'id':'b','gain':2.0}],
                        'samples':9007199254740993,'enabled':True}}
    one = service.projects.configure(project,'work','owner',base_revision=ws['base_revision'],entity=original)
    edited = deepcopy(original)
    edited['name'] = 'calibration-v2'
    edited['data'].update(stations=[{'id':'b','gain':2},{'id':'a','gain':5}],samples=9007199254740992)
    two = service.projects.configure(project,'work','owner',base_revision=one['revision'],entity=edited,json_origin=original['name'])
    assert two['status']=='accepted',two
    item = service.projects.read(project,'work','owner')['project']['items'][edited['name']]['data']
    assert type(item['stations'][0]['gain']) is float and type(item['stations'][1]['gain']) is int
    assert item['samples']==9007199254740993 and item['enabled'] is True
