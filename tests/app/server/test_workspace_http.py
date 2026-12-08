"""Real sessions and scoped credentials for private workspace files and jobs."""

from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient

from planner.domain import EngineProfile, PipelineDefinition


def test_scoped_workspace_transport_revocation_and_source_drafts(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    for name in ('owner', 'other'):
        app.state.auth.create_user(name, 'bounded-workspace-password', 'admin')
    with TestClient(app) as owner, TestClient(app) as other, TestClient(app) as credential:
        login = owner.post('/api/session/login', json={'username': 'owner', 'password': 'bounded-workspace-password'}).json()
        owner.headers['x-csrf-token'] = login['csrf_token']
        other.post('/api/session/login', json={'username': 'other', 'password': 'bounded-workspace-password'})
        created = owner.post('/api/v1/projects', json={}).json()
        project, revision = created['project_id'], created['revision']
        root = '/api/v1/projects/' + project
        owner.post(root + '/branches', json={'revision': revision, 'branch_id': 'work'})
        graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
            steps={'read': {'operation': 'inspect', 'obj': None, 'get': 'name'}}).to_dict()
        saved = owner.post(root + '/branches/work/configure', json={'base_revision': revision, 'entity': graph}).json()
        result = owner.post(root + '/workspaces', json={'branch_id': 'work', 'revision': saved['revision'], 'graph_name': 'graph'})
        assert result.status_code == 200, result.text
        workspace = result.json()
        url = root + '/workspaces/' + workspace['id']
        token = owner.post(url + '/credential').json()
        assert token['agent_id'] == 'workspace:' + workspace['id']
        credential.headers['Authorization'] = 'Bearer ' + token['token']
        assert credential.get(url).status_code == 200
        assert other.get(url).status_code == 404
        assert credential.get(root + '/workspaces/' + 'f' * 32).status_code == 404
        denied = credential.post(url + '/credential')
        assert denied.status_code == 403
        source = credential.get(url + '/file', params={'path': 'workflow.py'}).json()
        assert 'PipelineDefinition' in source['text']
        bad = credential.post(url + '/files', headers={'Idempotency-Key': 'bad'}, json={'version': 1, 'changes': {'workflow.py': 'broken('}})
        assert bad.status_code == 200
        apply = credential.post(url + '/apply', headers={'Idempotency-Key': 'apply'}, json={
            'version': 2, 'base_revision': saved['revision'], 'graph_name': 'new', 'bindings': {}})
        assert apply.status_code == 400 and apply.json()['code'] == '1299_SOURCE_SYNTAX'
        assert owner.get(root + '/branches/work').json()['revision'] == saved['revision']
        assert credential.get(url + '/file', params={'path': 'workflow.py'}).json()['text'] == 'broken('
        assert credential.post(url + '/disconnect', json={}).status_code == 200
        assert credential.get(url).status_code == 401
