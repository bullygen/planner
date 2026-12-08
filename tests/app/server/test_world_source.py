"""The world board projects an unfinished layout without publishing or running it."""
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


def test_world_preview_and_python_edit(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        session = client.post('/api/session/register', json={'username':'author', 'password':'fixture-password-123'}).json()
        client.headers['x-csrf-token'] = session['csrf_token']
        created = client.post('/api/v1/projects', json={}).json()
        revision = created['revision']
        root = '/api/v1/projects/' + created['project_id']
        assert client.post(root+'/branches', json={'revision':revision, 'branch_id':'work'}).is_success
        url = root+'/branches/work'
        world = {'type':'DataProduct','name':'world','data':{'schema_version':'experiment-system-1.0','system_id':'антенна',
            'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
        body = {'revision':revision, 'entity':world}
        preview = client.post(url+'/world-preview', json=body)
        assert preview.is_success, preview.text
        text = preview.json()['source_text'].replace('антенна','телескоп') + '\n# Комментарий физика\ndef my_analysis():\n    return 17\n'
        parsed = client.post(url+'/world-preview', json={**body, 'source_text':text})
        assert parsed.is_success and parsed.json()['world']['data']['system_id'] == 'телескоп'
        assert client.get(url).json()['revision'] == revision
