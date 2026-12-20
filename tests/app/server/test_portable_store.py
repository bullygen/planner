"""An offline copy of the SQLite store includes project Git, files, ACLs and revisions."""
import shutil
import zipfile

from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app


def test_open_zip_with_git_without_original(tmp_path, monkeypatch):
    monkeypatch.delenv('APS_DATABASE_URL', raising=False)
    old = tmp_path/'old'
    def app_at(root):
        return create_app(root, allow_insecure_lan=True, allowed_hosts=['testserver'], authentication_mode='password')
    app = app_at(old)
    app.state.auth.create_user('owner', 'local-portability-test-password', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username':'owner', 'password':'local-portability-test-password'})
        client.headers['x-csrf-token'] = login.raise_for_status().json()['csrf_token']
        project = client.post('/api/v1/projects', json={'title':'Portable'}).raise_for_status().json()
        project_id = project['project_id']
        base = '/api/v1/projects/' + project_id
        source = client.post(base+'/workspaces', json={'branch_id':'main','revision':project['revision'],'graph_name':''}).raise_for_status().json()
        ws = base+'/workspaces/'+source['id']
        client.post(ws+'/files', json={'version':source['version'],'changes':{'analysis.py':'# мой файл\n'}},
                    headers={'Idempotency-Key':'source-file'}).raise_for_status()
        client.post(base+'/docs/antenna.md', json={'base_commit':None,'markdown':'# Антенна\n'},
                    headers={'Idempotency-Key':'article'}).raise_for_status()
        cookies = dict(client.cookies)
    app.state.jobs.queue.database.close()
    root = old
    assert {p.name for p in root.iterdir()} == {'aps.sqlite','projects'}
    package = tmp_path/'transfer.zip'
    with zipfile.ZipFile(package,'w') as archive:
        for file in root.rglob('*'):
            archive.write(file, file.relative_to(root))
    shutil.rmtree(root)
    restored = tmp_path/'another-machine'
    with zipfile.ZipFile(package) as archive:
        archive.extractall(restored)
    reopened = app_at(restored)
    with TestClient(reopened) as client:
        client.cookies.update(cookies)
        assert client.get(base+'/branches/main').raise_for_status().json()['revision'] == project['revision']
        assert client.get(ws+'/file',params={'path':'analysis.py'}).raise_for_status().json()['text'] == '# мой файл\n'
        assert client.get(base+'/docs/antenna.md').raise_for_status().json()['markdown'] == '# Антенна\n'
    reopened.state.jobs.queue.database.close()
