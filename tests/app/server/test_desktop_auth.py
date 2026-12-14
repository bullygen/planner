"""A Desktop connection outlives the browser, but never a revocation or 90 idle days."""

import pytest
from aps_app.adapters.web.api import create_app
from aps_app.db.schema import auth_tokens
from fastapi.testclient import TestClient
from planner.errors import PlannerError
from sqlalchemy import insert, select

AUDIENCE = 'aps-desktop-v1'
URL = '/api/v1/tokens'
DAY = 86400
PASSWORD = 'desktop-fixture-long-password'


@pytest.fixture
def desktop(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    auth = app.state.auth
    now = [1_800_000_000.]
    auth.clock = lambda: now[0]
    user = auth.create_user('reader', PASSWORD, 'member')
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'reader', 'password': PASSWORD})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        yield client, auth, user, now


def issue(client):
    response = client.post(URL + '/desktop', json={'scopes': ['read', 'edit']})
    assert response.status_code == 200, response.text
    return response.json()


def test_desktop_requires_session_csrf_and_fixed_audience(desktop):
    client, auth, user, now = desktop
    issued = issue(client)
    assert issued['audience'] == AUDIENCE and issued['agent_id'] == 'codex-desktop'
    assert issued['project_id'] == '' and issued['expires'] == now[0] + 90 * DAY
    for extra in ({'scopes': ['run']}, {'scopes': ['read', 'members']}, {'scopes': 'read'},
                  {'project_id': 'any'}, {'agent_id': 'codex'}, {'ttl_seconds': 60}, {'audience': 'aps-api-v1'}):
        bad = client.post(URL + '/desktop', json={'scopes': ['read'], **extra})
        assert bad.json()['code'] == '1508_TOKEN_POLICY_INVALID'
    forged = client.post(URL, json={'scopes': ['read'], 'project_id': 'any', 'audience': AUDIENCE})
    assert forged.json()['code'] == '1508_TOKEN_POLICY_INVALID'
    assert client.post(URL + '/desktop', headers={'x-csrf-token': ''}, json={'scopes': ['read']}).status_code == 403
    for audience in ('aps-api-v1', 'aps-mcp-v1'):
        with pytest.raises(PlannerError, match='TOKEN_AUDIENCE'):
            auth.authenticate_token(issued['token'], audience=audience)
    assert auth.tokens(user, audience=AUDIENCE)[0]['last_used'] is None
    client.cookies.clear()
    assert client.post(URL + '/desktop', json={'scopes': ['read']}).status_code == 401


def test_desktop_renews_on_use_only_and_expires_after_inactivity(desktop):
    client, auth, user, now = desktop
    issued = issue(client)
    assert client.post('/api/session/logout', json={}).is_success
    now[0] += 89 * DAY
    who = auth.authenticate_token(issued['token'], audience=AUDIENCE)
    assert who['user_id'] == user and who['scopes'] == ['edit', 'read']
    active = auth.tokens(user, audience=AUDIENCE)[0]
    assert active['expires'] == now[0] + 90 * DAY and active['last_used'] == now[0]
    now[0] += 89 * DAY
    auth.authenticate_token(issued['token'], audience=AUDIENCE)
    now[0] += 90 * DAY
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        auth.authenticate_token(issued['token'], audience=AUDIENCE)
    assert auth.tokens(user, audience=AUDIENCE)[0]['expires'] == now[0]


def test_desktop_listing_and_immediate_revocation(desktop):
    client, auth, user, now = desktop
    issued = issue(client)
    now[0] += 1
    auth.authenticate_token(issued['token'], audience=AUDIENCE)
    # A long history of newer revoked connections must not hide a still active one.
    with auth.database.transaction(write=True) as db:
        row = dict(db.execute(select(auth_tokens).where(auth_tokens.c.id == issued['id'])).mappings().one())
        db.execute(insert(auth_tokens), [dict(row, id=str(i), token_hash=str(i), revoked=1, created=now[0]) for i in range(201)])
    listing = client.get(URL, params={'audience': AUDIENCE})
    assert issued['token'] not in listing.text and 'token_hash' not in listing.text
    assert any(item['id'] == issued['id'] and item['last_used'] == now[0] for item in listing.json())
    with pytest.raises(PlannerError, match='TOKEN_NOT_FOUND'):
        auth.revoke_token('somebody-else', issued['id'])
    assert client.delete(URL + '/' + issued['id']).is_success
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        auth.authenticate_token(issued['token'], audience=AUDIENCE)
    new = issue(client)
    auth.change_password('reader', PASSWORD + '-new', 'reader')
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        auth.authenticate_token(new['token'], audience=AUDIENCE)
