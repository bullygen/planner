import hashlib

import pytest
from aps_app.projects.uploads import InputUpload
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
    first = owner.put(route, params=params, content=content).raise_for_status().json()
    assert first == owner.post(root + '/inputs', params=params, content=content).raise_for_status().json()
    assert first['sha256'] == sha and first['size_bytes'] == len(content)
    assert owner.get(root + '/inputs').json()['inputs'] == [{'filename':'stations.cat', 'reference':first}]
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
