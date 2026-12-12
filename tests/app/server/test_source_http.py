"""Direct code admission, path guard, common worker and pinned source provenance."""

from aps_app.adapters.web.api import create_app
from aps_app.projects.code.managed import generate
from aps_app.jobs.worker import run_worker
from fastapi.testclient import TestClient

from planner.domain import EngineProfile, PipelineDefinition


def test_code_http_draft_guard_queue_and_immutable_source(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        session = client.post('/api/session/register', json={
            'username': 'author', 'password': 'fixture-password-123'}).json()
        client.headers['x-csrf-token'] = session['csrf_token']
        created = client.post('/api/v1/projects', json={}).json()
        project, revision = created['project_id'], created['revision']
        root = '/api/v1/projects/' + project
        assert client.post(root + '/branches', json={'revision': revision, 'branch_id': 'work'}).status_code == 200
        url = root + '/branches/work'
        configured = client.post(url + '/configure', json={'base_revision': revision,
            'entity': {'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 17}}})
        assert configured.status_code == 200, configured.text
        revision = configured.json()['revision']
        graph = PipelineDefinition(name='source_graph', profile=EngineProfile(name='explicit'), steps={
            'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
        # An empty board must show its calls without loading even a large science project.
        from unittest.mock import patch
        with patch.object(app.state.project_service, '_snapshot', side_effect=AssertionError('unexpected project load')):
            fresh = client.post(url + '/workflow-preview', json={
                'revision': revision, 'entity': {**graph, 'steps': {'read': {
                    'operation': 'inspect', 'obj': '@input', 'attributes': {'get': 'data'}, 'after': []}}},
                'bindings': {'input': 'input'}, 'source_origin': None})
        assert fresh.status_code == 200, fresh.text
        assert 'planner.inspect(input' in fresh.json()['source_text']
        text = '# Keep my comment\n' + generate(graph).text + '\nraise RuntimeError("not executed by API")\n'
        body = {'base_revision': revision, 'object_name': graph['name'], 'source_text': text, 'bindings': {'input': 'input'}}
        # Invalid text is a durable private draft, not a replacement for the graph.
        invalid = client.post(url + '/workflow', json={**body, 'source_text': 'broken('})
        assert invalid.status_code == 400, invalid.text
        draft = client.get(root + '/drafts/' + invalid.json()['draft_id']).json()
        assert draft['payload']['source_text'] == 'broken('
        assert client.get(url).json()['revision'] == revision
        guarded = dict(graph, steps={'read': {'operation': 'inspect', 'obj': None, 'path': '/etc/passwd'}})
        rejected = client.post(url + '/workflow', json={**body, 'source_text': generate(guarded).text})
        assert rejected.json()['code'] == '0221_CONFIG_PATH_FORBIDDEN', rejected.text
        accepted = client.post(url + '/workflow', json=body)
        assert accepted.status_code == 200, accepted.text
        revision = accepted.json()['revision']
        saved = client.get(url + '/workflow', params={'object_name': graph['name']}).json()
        assert saved['source_text'] == text and not saved['generated']
        # A board preview uses the same rewrite as publication and leaves the branch untouched.
        edited = dict(graph, name='my_copy')
        edited['steps'] = {'read': {'operation': 'inspect', 'obj': '@input', 'get': 'name'}}
        preview = client.post(url + '/workflow-preview', json={'revision': revision, 'entity': edited,
            'source_origin': graph['name'], 'bindings': {'input': 'input'}})
        assert preview.status_code == 200, preview.text
        assert '# Keep my comment' in preview.json()['source_text']
        from aps_app.projects.code.managed import parse
        assert parse(preview.json()['source_text']).entity['steps']['read']['get'] == 'name'
        assert client.get(url).json()['revision'] == revision
        conflict = client.post(url + '/workflow', json=body)
        assert conflict.status_code == 409 and conflict.json()['current_revision'] == revision
        submitted = client.post(url + '/jobs', json={'revision': revision, 'operation': 'run_pipeline',
            'object_name': graph['name'], 'attributes': {'bindings': {'input': 'input'}}}, headers={'Idempotency-Key': 'code-worker'})
        assert submitted.status_code == 200, submitted.text
        job_id = submitted.json()['job_id']
        run_worker(app.state.store.root, once=True, job_id=job_id)
        result = client.get(root + '/jobs/' + job_id + '/result')
        assert result.status_code == 200, result.text
        result = result.json()
        assert result['result']['data']['steps']['read']['output']['value'] == {'value': 17}
        context = result['manifest']['provenance']['experiment_revision']
        assert context['revision'] == revision
        assert context['workflow_source']['source_hash'] == saved['source_hash']
        assert context['workflow_source']['artifact']['sha256']
