"""Static WebUI registration, separate APS accounts, one-use authorization codes."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient

from .test_mcp import rpc


def test_personal_grants_and_revocation(tmp_path, monkeypatch):
    issuer = 'https://testserver'
    redirect = 'https://webui.test/oauth/clients/mcp:aps/callback'
    monkeypatch.setenv('APS_PUBLIC_URL', issuer)
    monkeypatch.setenv('APS_OAUTH_CALLBACK', redirect)
    monkeypatch.setenv('APS_OAUTH_CLIENT_SECRET', 'test-local-client-only-32-characters')
    app = create_app(tmp_path, allowed_hosts=['testserver'])
    verifier = 'x' * 50
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    auth = ('aps', 'test-local-client-only-32-characters')
    request = dict(response_type='code', client_id='aps', redirect_uri=redirect, state='opaque',
                   code_challenge_method='S256', code_challenge=challenge, resource=issuer + '/mcp/')
    with TestClient(app, base_url=issuer) as client:
        meta = client.get('/.well-known/oauth-protected-resource/mcp/').json()
        assert meta['authorization_servers'] == [issuer]
        assert 'resource_metadata=' in client.post('/mcp/', json={}).headers['www-authenticate']
        assert client.get('/.well-known/oauth-authorization-server').json()['code_challenge_methods_supported'] == ['S256']
        for invalid in [dict(redirect_uri=redirect + 'x'), dict(code_challenge_method='plain'), dict(resource='https://other/mcp/')]:
            assert client.get('/oauth/authorize', params=request | invalid, follow_redirects=False).status_code == 400
        keys = []
        for name in ('alice', 'bob'):
            login = client.post('/api/session/register', json={'username': name, 'password': 'a-fixture-long-password'}).json()
            client.headers['x-csrf-token'] = login['csrf_token']
            project = client.post('/api/v1/projects', json={'title': name}).raise_for_status().json()
            result = client.get('/oauth/authorize', params=request, follow_redirects=False)
            uri = '/api/v1/oauth/requests/' + urlsplit(result.headers['location']).fragment.split('=', 1)[1]
            assert client.get(uri).json()['redirect_uri'] == redirect
            assert 'edit' in client.get(uri).json()['scopes']
            consent = client.post(uri, json={'allow': True, 'scopes': ['read']}).raise_for_status().json()
            assert consent['redirect_uri'].startswith(redirect + '?')
            params = parse_qs(urlsplit(consent['redirect_uri']).query)
            assert params['state'] == ['opaque']
            body = dict(grant_type='authorization_code', code=params['code'][0], code_verifier=verifier, redirect_uri=redirect, resource=issuer + '/mcp/')
            result = client.post('/oauth/token', auth=auth, data=body)
            assert result.is_success, result.text
            assert client.post('/oauth/token', auth=auth, data=body).status_code == 400
            key = {'token': result.json()['access_token']}
            assert rpc(client, key, 'tools/call', {'name': 'get_context', 'arguments': {}}).json()['result']['structuredContent']['data']['projects'][0]['project_id'] == project['project_id']
            keys.append(key)
        rows = client.get('/api/v1/tokens?audience=aps-mcp-v2').json()
        assert len(rows) == 1 and rows[0]['oauth']
        assert client.delete('/api/v1/tokens/' + rows[0]['id']).is_success
        assert [rpc(client, k, 'tools/list').status_code for k in keys] == [200, 401]
