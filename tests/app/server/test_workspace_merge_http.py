"""The source merge uses the same session, revision and private workspace API."""

from fastapi.testclient import TestClient
from aps_app.adapters.web.api import create_app
from planner.domain import EngineProfile, PipelineDefinition


def test_graph_to_workspace_merge_is_authenticated_explicit_and_does_not_republish(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    for actor in ('owner', 'other'):
        app.state.auth.create_user(actor, 'bounded-merge-test-password', 'admin')
    with TestClient(app) as client, TestClient(app) as other:
        login = client.post('/api/session/login', json={'username': 'owner', 'password': 'bounded-merge-test-password'}).json()
        client.headers['x-csrf-token'] = login['csrf_token']
        other.post('/api/session/login', json={'username': 'other', 'password': 'bounded-merge-test-password'})
        created = client.post('/api/v1/projects', json={}).json(); root = '/api/v1/projects/' + created['project_id']
        client.post(root + '/branches', json={'revision': created['revision'], 'branch_id': 'work'})
        graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
            steps={'read': {'operation': 'inspect', 'obj': None, 'get': 'name'}}).to_dict()
        saved = client.post(root + '/branches/work/configure', json={'base_revision': created['revision'], 'entity': graph}).json()
        ws = client.post(root + '/workspaces', json={'branch_id': 'work', 'revision': saved['revision'], 'graph_name': 'graph'}).json()
        graph['name'] = 'edited'; graph['steps']['read']['get'] = 'type'
        changed = client.post(root + '/branches/work/configure', json={
            'base_revision': saved['revision'], 'entity': graph, 'source_origin': 'graph'}).json()
        url = root + '/workspaces/' + ws['id']
        payload = {'version': 1, 'target_revision': changed['revision'], 'target_graph': 'edited'}
        preview = client.post(url + '/merges', headers={'Idempotency-Key': 'compare'}, json=payload)
        assert preview.status_code == 200, preview.text
        draft = preview.json(); assert draft['status'] == 'ready'
        file_url = url + '/merges/' + draft['request_id'] + '/file'
        assert other.get(file_url, params={'path': 'workflow.py'}).status_code == 404
        assert "'type'" in client.get(file_url, params={'path': 'workflow.py'}).json()['merged']
        endpoint = url + '/merges/' + draft['request_id'] + '/apply'
        applied = client.post(endpoint, headers={'Idempotency-Key': 'merge'}, json={'version': 1, 'resolutions': {}})
        assert applied.status_code == 200 and applied.json()['status'] == 'merged', applied.text
        assert client.post(endpoint, headers={'Idempotency-Key': 'merge'}, json={'version': 1, 'resolutions': {}}).json() == applied.json()
        assert client.get(root + '/branches/work').json()['revision'] == changed['revision']
        assert "'edited'" in client.get(url + '/file', params={'path': 'workflow.py'}).json()['text']
        source = client.get(root + '/branches/work/workflow', params={'object_name': 'edited'}).json()
        assert 'source_parent' not in source
