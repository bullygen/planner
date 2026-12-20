"""HTTP Host на пустом приложении; проверки не создают вычислительные задания."""

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from aps_app.adapters.web.api import create_app
from aps_app.adapters.web.hosts import host_name

SPEC = importlib.util.spec_from_file_location('aps_deploy_hosts', Path(__file__).parents[3] / 'deploy/profiles/deploy.py')
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


@pytest.mark.parametrize('value,expected', [('LOCALHOST', 'localhost'), ('planner.example.org.', 'planner.example.org'),
    ('aps_server', 'aps_server'), ('127.0.0.1', '127.0.0.1'), ('::1', '[::1]'),
    ('[2001:0DB8:0:0:0:0:0:1]', '[2001:db8::1]')])
def test_standalone_launcher_and_server_agree_on_host_names(value, expected):
    assert host_name(value) == deploy.host_name(value) == expected


@pytest.mark.parametrize('hosts', [[], 'localhost', ['*'], ['*.example.org'], ['host:8000'], [None],
    ['https://host'], ['[::1]%lo'], ['a..b'], ['host\n'], ['-host']])
def test_bad_allowed_hosts_fail_before_creating_storage(tmp_path, hosts):
    with pytest.raises(ValueError, match=r'^\d{4}_HOST_CONFIGURATION_INVALID:'):
        create_app(tmp_path / 'data', plugins=(), allowed_hosts=hosts)
    assert not (tmp_path / 'data').exists()


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True,
                     allowed_hosts=['planner.example.org', '127.0.0.1', '[::1]', '[2001:db8::1]'])
    with TestClient(app) as value:
        yield value


@pytest.mark.parametrize('host', ['planner.example.org', 'PLANNER.EXAMPLE.ORG:8000', 'planner.example.org.',
    '127.0.0.1:8000', '[::1]', '[::1]:8000', '[2001:0DB8:0:0:0:0:0:1]:443'])
def test_ipv4_ipv6_and_names_reach_health_but_still_require_auth(client, host):
    response = client.get('/health', headers={'Host': host})
    assert response.status_code == 200 and response.json()['service'] == 'mission-planner'
    assert 'content-security-policy' in response.headers
    assert client.get('/api/projects', headers={'Host': host}).status_code == 401


@pytest.mark.parametrize('host', ['attacker.example', '[2001:db8::2]', 'planner.example.org.attacker',
    'planner.example.org:abc', 'planner.example.org:0', 'planner.example.org:65536',
    'planner.example.org:', 'planner.example.org/path', 'planner.example.org?query',
    'planner.example.org#fragment', 'user@planner.example.org', 'planner.example.org,attacker',
    '::1', '[::1', '[::1]suffix', '[::1]:bad'])
def test_invalid_host_is_a_controlled_error_before_url_parsing(client, host):
    response = client.get('/health', headers={'Host': host, 'X-Forwarded-Host': 'planner.example.org'})
    assert response.status_code == 400
    assert response.json() == {'code': '0487_HOST_FORBIDDEN', 'message': 'Недопустимый HTTP Host'}


def test_duplicate_and_missing_host_are_rejected(client):
    response = client.get('/health', headers=[('Host', 'planner.example.org'), ('Host', 'planner.example.org')])
    assert response.status_code == 400 and response.json()['code'] == '0487_HOST_FORBIDDEN'
    request = client.build_request('GET', '/health')
    del request.headers['host']
    response = client.send(request)
    assert response.status_code == 400 and response.json()['code'] == '0487_HOST_FORBIDDEN'


def test_ipv6_origin_is_preserved_for_session_mutations(client):
    response = client.post('/api/session/logout', headers={'Host': '[::1]:8000', 'Origin': 'http://[::1]:8000'})
    assert response.status_code == 401 and response.json()['code'] == '0104_AUTH_REQUIRED'
    response = client.post('/api/session/logout', headers={'Host': '[::1]:8000', 'Origin': 'http://[::1]:8001'})
    assert response.status_code == 403 and response.json()['code'] == '0848_ORIGIN_FORBIDDEN'
    response = client.post('/api/session/logout', headers={'Host': '[::1]:8000', 'Origin': 'http://[bad'})
    assert response.status_code == 403 and response.json()['code'] == '0848_ORIGIN_FORBIDDEN'


def test_framework_errors_are_numbered_and_do_not_echo_inputs(tmp_path):
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])

    @app.get('/probe')
    def probe(offset: int):
        raise RuntimeError('private-value')

    with TestClient(app, raise_server_exceptions=False) as client:
        for method, path, status, symbol in [
            ('GET', '/absent', 404, 'HTTP_ROUTE_NOT_FOUND'),
            ('POST', '/health', 405, 'HTTP_METHOD_NOT_ALLOWED'),
            ('GET', '/probe?offset=private-value', 422, 'HTTP_REQUEST_INVALID'),
            ('GET', '/probe?offset=42', 500, 'HTTP_SERVER_FAILURE'),
        ]:
            response = client.request(method, path)
            assert response.status_code == status and 'private-value' not in response.text
            if status == 405:
                assert 'GET' in response.headers['allow']
            body = response.json()
            assert body['code'][:4].isdigit() and body['code'][4:] == '_' + symbol
            assert body['message'] and response.headers['cache-control'] == 'no-store'
