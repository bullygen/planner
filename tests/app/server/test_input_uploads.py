import hashlib

import pytest
from aps_app.projects.inputs.uploads import InputUpload
from planner.errors import PlannerError

from .test_project_http import clients
from .test_projects import service

__all__ = ['clients', 'service']


def test_streamed_inputs_verify_bytes_apply_current_acl_and_preserve_copies(clients):
    app, users = clients
    owner, limited = users['owner'], users['editor']
    created = owner.post('/api/v1/projects', json={}).json()
    project, base = created['project_id'], created['revision']
    root = '/api/v1/projects/' + project
    content = b'scientific catalogue\n' * 384000
    sha = hashlib.sha256(content).hexdigest()
    params = {'size_bytes': len(content), 'filename': 'stations.cat'}
    route = root + '/inputs/' + sha
    assert owner.put(route, params=params, content=b'wrong').status_code == 400
    assert owner.put(route, params=params, content=b'!' * len(content)).json()['code'] == '0084_ARTIFACT_CHANGED'
    assert not owner.get(root + '/inputs').json()['inputs']
    for name in ('/observing/night.cat', '../night.cat', 'station//night.cat', 'station/./night.cat',
                 'C:/night.cat', 'station\\night.cat', 'station/'):
        bad = owner.post(root + '/inputs', params={'size_bytes':1,'filename':name}, content=b'x')
        assert bad.status_code == 400 and bad.json()['code'].endswith('_INPUT_INVALID')
    from urllib.parse import unquote
    response = owner.put(route, params=params, content=content).raise_for_status()
    assert unquote(response.headers['X-APS-Input-Name']) == 'stations.cat'
    first = response.json()
    assert first == owner.post(root + '/inputs', params=params, content=content).raise_for_status().json()
    assert first['sha256'] == sha and first['size_bytes'] == len(content)
    assert owner.get(root + '/inputs').json()['inputs'] == [{'filename':'stations.cat', 'reference':first}]
    qualified = {'size_bytes':1, 'filename':'станция/catalogue.cat'}
    nested = owner.post(root + '/inputs', params=qualified, content=b'x').raise_for_status().json()
    previous = owner.post(root + '/inputs', params={**qualified,'filename':'alias.cat'}, content=b'x',
                          headers={'content-type':'text/csv'}).raise_for_status()
    assert previous.json() == nested and unquote(previous.headers['X-APS-Input-Name']) == qualified['filename']
    assert {'filename':qualified['filename'],'reference':nested} in owner.get(root + '/inputs').json()['inputs']
    assert limited.get(root + '/inputs').status_code == 404
    owner.put(root + '/members/editor', json={'role':'editor', 'read_paths':['/items/x'], 'write_paths':['/items/x']})
    assert limited.get(root + '/inputs').status_code == limited.put(route, params=params, content=content).status_code == 403
    owner.post(root + '/branches', json={'branch_id':'work','revision':base}).raise_for_status()
    source = owner.post(root + '/branches/work/configure', json={'base_revision':base, 'entity':{
        'type':'DataProduct','name':'catalogue','format_id':'fixture','artifacts':{'stations':first}}}).raise_for_status().json()['revision']
    copy = owner.post(root + '/forks', json={'title':'Copied catalogue','revision':source}, headers={'Idempotency-Key':'copy'}).json()
    assert owner.get('/api/v1/projects/' + copy['project_id'] + '/inputs').json()['inputs'] == [{'filename':'stations.cat', 'reference':first}]


def test_pending_uploads_reserve_quota_and_recheck_permission_at_finish(service):
    project = service.create('owner')['project_id']
    service.set_member(project, 'owner', 'editor', role='editor')
    def size():
        return sum(p.stat().st_size for p in service.store.project_path(project).rglob('*') if p.is_file())
    service.store.quota_bytes = size() + 1500
    first = InputUpload(service, project, 'editor', None, 1000, 'text/plain', 'a.cat')
    try:
        first.begin()
        second = InputUpload(service, project, 'owner', None, 1000, 'text/plain', 'b.cat')
        with pytest.raises(PlannerError, match='QUOTA_EXCEEDED'):
            second.begin()
        first.write(b'1' * 1000)
        service.remove_member(project, 'owner', 'editor')
        with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
            first.finish()
    finally:
        first.close()
    assert not list((service.store.project_path(project) / 'tmp').glob('.input-upload-*'))
    # Both files finish under the same logical name after both streams have received their bytes.
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from aps_app.projects.inputs.uploads import input_catalogue
    finish = Barrier(2)
    def publish(payload):
        value = InputUpload(service, project, 'owner', None, len(payload), 'text/plain', 'night/C04.cat')
        try:
            value.begin()
            value.write(payload)
            finish.wait(timeout=10)
            return value.finish()['sha256']
        except PlannerError as error:
            assert 'Это имя уже занято. Укажите другой путь в проекте' in str(error)
            return error.code
        finally:
            value.close()
    payloads = [b'first measurement', b'other measurement']
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(publish, payloads))
    assert sum(result.endswith('_INPUT_INVALID') for result in results) == 1, results
    rows = input_catalogue(service,project,'owner',after='',limit=5)['inputs']
    assert len(rows) == 1 and rows[0]['filename'] == 'night/C04.cat'
    for payload in payloads:
        sha = hashlib.sha256(payload).hexdigest()
        stored = service.store.project_path(project)/'objects'/'sha256'/sha[:2]/sha
        assert stored.exists() == (sha == rows[0]['reference']['sha256'])



def test_large_file_catalogue_keeps_selected_inputs_within_the_git_limit():
    from planner.world_source import with_world_inputs, world_inputs_from_source
    from aps_app.projects.code.physical_sources import update_file_choices
    from aps_app.workspaces.source.git import MAX_FILE
    from planner.storage.local_project_store import artifact_reference

    entries = {f'survey/{number}.cat': artifact_reference(hashlib.sha256(str(number).encode()).hexdigest(), 100,
               media_type='text/plain',role='project-input').to_dict() for number in range(2500)}
    source = """def world_inputs():
    return {}

def make_world():
    world = World.draft('survey', inputs=world_inputs())
    world.input_file('survey/2499.cat')
    return world
"""
    data = world_inputs_from_source(source)
    data['input_files'] = {'eop': entries['survey/0.cat']}
    selected = {'world.py': with_world_inputs(source, data)}
    changed = update_file_choices(selected, entries.items())
    data = world_inputs_from_source(changed['world.py'])
    assert len(changed['world.py'].encode()) <= MAX_FILE
    assert data['input_files'] == {'eop':entries['survey/0.cat'], 'survey/2499.cat':entries['survey/2499.cat']}


def test_binary_inputs_replace_by_name_with_compare_and_swap(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    root = '/api/v1/projects/' + created['project_id']
    inputs = root + '/inputs'
    name = 'оптика/экран.vtk'
    original = b'# vtk DataFile Version 3.0\nshape\nBINARY\n' + bytes(range(256)) * 2200
    changed = original[:-1] + b'X'

    def put(data, previous=None):
        params = dict(filename=name, size_bytes=len(data))
        if previous:
            params['replace_sha256'] = previous['sha256']
        return owner.put(inputs + '/' + hashlib.sha256(data).hexdigest(), params=params, content=data)

    first = put(original).raise_for_status().json()
    url = inputs + '/' + first['sha256']
    assert owner.get(url).raise_for_status().content == original
    assert users['editor'].get(url).status_code == 404
    owner.put(root + '/members/editor', json={'role':'editor', 'read_paths':['/items/x'], 'write_paths':['/items/x']})
    assert users['editor'].get(url).status_code == 403
    base = created['revision']
    owner.post(root + '/branches', json={'branch_id':'work', 'revision':base}).raise_for_status()
    source = owner.post(root + '/branches/work/configure', json={'base_revision':base, 'entity':{
        'type':'DataProduct','name':'geometry','format_id':'mesh','artifacts':{'mesh':first}}}).raise_for_status().json()['revision']
    assert put(changed).status_code == 400
    second = put(changed, first).raise_for_status().json()
    assert put(changed, first).raise_for_status().json() == second
    assert put(b'other writer', first).status_code == 409
    assert owner.get(inputs).json()['inputs'] == [{'filename': name, 'reference': second}]
    assert owner.get(inputs + '/' + second['sha256']).raise_for_status().content == changed
    assert owner.get(url).status_code == 404
    copy = owner.post(root + '/forks', json={'title':'Older mesh', 'revision':source},
                      headers={'Idempotency-Key':'copy-mesh'}).raise_for_status().json()
    copied = '/api/v1/projects/' + copy['project_id'] + '/inputs'
    assert owner.get(copied).json()['inputs'] == [{'filename': name, 'reference': first}]
    assert owner.get(copied + '/' + first['sha256']).raise_for_status().content == original
    assert put(original, second).raise_for_status().json() == first
    assert owner.get(url).content == original
