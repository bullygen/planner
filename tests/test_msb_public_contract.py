"""PDF §§1.1–2, 4: публичный MSB и HTTP ошибки, без физических движков."""

import ast
from pathlib import Path

import msb_arch
from msb_arch import Response, ValidationError
import pytest

import mission_planner
from mission_planner.adapters.web.api import operation_value, create_app
from mission_planner.errors import PlannerError


def test_entire_installed_package_imports_only_root_public_msb_exports():
    """Защитить все уровни от прямых импортов внутренних pipeline/storage классов."""
    root = Path(mission_planner.__file__).parent
    found = []
    for path in root.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split('.')[0] == 'msb_arch':
                assert node.module == 'msb_arch', (path, node.lineno, node.module)
                assert all(alias.name in msb_arch.__all__ for alias in node.names), (path, node.lineno)
                found.append(path)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] == 'msb_arch':
                        assert alias.name == 'msb_arch', (path, node.lineno, alias.name)
                        found.append(path)
    assert found, 'Installed package must contain the actual MSB boundary'


@pytest.mark.parametrize('error_type', sorted({name for name in msb_arch.__all__
    if isinstance(getattr(msb_arch, name), type) and issubclass(getattr(msb_arch, name), ValidationError)}
    | {'KeyError', 'ValueError', 'TypeError'}))
def test_public_validation_errors_preserve_client_error_without_exposing_values(error_type):
    """Имена получены из настоящего public API; секретная строка не проходит в HTTP."""
    response = Response(error='private configuration /srv/private', error_type=error_type)
    with pytest.raises(PlannerError) as captured:
        operation_value(response)
    assert captured.value.code == 'INPUT_INVALID'
    assert '/srv/private' not in str(captured.value)
    assert captured.value.details['error_type'] == error_type


@pytest.mark.parametrize('error_type', ['RuntimeError', 'HandlerError', 'UnknownPluginError', None])
def test_unknown_and_handler_failures_remain_internal_errors(error_type):
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='private implementation /srv/private', error_type=error_type))
    assert captured.value.code == 'OPERATION_FAILED'
    assert '/srv/private' not in str(captured.value)


def test_response_value_and_domain_error_code_keep_the_public_contract():
    assert operation_value(Response(status=True, result={'count': 0})) == {'count': 0}
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='RESOURCE_UNAVAILABLE: Нет ресурса', error_type='PlannerError'))
    assert captured.value.code == 'RESOURCE_UNAVAILABLE'
    assert captured.value.details == {'structured_details_available': False}


def test_grouped_msb_edit_is_atomic_and_preserves_identity_after_rejection():
    """Связанные start/end меняются вместе; ошибка не оставляет частичную запись."""
    from mission_planner.domain import TimeWindow
    window = TimeWindow(name='window', start_s=1., end_s=3.)
    window.set({'start_s': 10., 'end_s': 12.})
    assert (window.start_s, window.end_s) == (10., 12.)
    identity = window.fingerprint()
    for invalid in ({'start_s': 20., 'end_s': 19.}, {'start_s': 11., 'end_s': 'invalid'}):
        with pytest.raises(ValidationError):
            window.set(invalid)
        assert window.fingerprint() == identity
        assert (window.start_s, window.end_s) == (10., 12.)


def test_super_dispatches_existing_base_handler_for_new_subclass():
    """Расширению не нужен второй dispatcher или новый метод для каждого подтипа."""
    from msb_arch import Super
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject, TimeWindow

    class TaggedWindow(TimeWindow):
        tag: str = 'literal'

    class Duration(Super):
        OPERATION = 'duration'

        def _duration_timewindow(self, obj, attributes):
            return obj.end_s - obj.start_s

    planner = MissionPlanner(MissionProject(name='dispatch'), plugins=())
    planner.register_operation(Duration(planner))
    assert planner.duration(TaggedWindow(name='child', start_s=1., end_s=3.)) == 2.
    assert planner.metrics.snapshot()


def test_invalid_entity_via_http_does_not_mutate_project(tmp_path):
    """Реальная граница MSB from_dict → Response → HTTP; модели прибора не создаются."""
    from fastapi.testclient import TestClient
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id': 'msb-only'}).status_code == 200
        url = '/api/projects/msb-only'
        before = client.get(url).json()
        response = client.post(url + '/operations/configure', json={'fingerprint': before['fingerprint'],
            'attributes': {'entity': {'type': 'DataProduct', 'name': 'invalid', 'format_id': 'literal', 'data': []}}})
        assert response.status_code == 400, response.text
        assert response.json()['code'] == 'INPUT_INVALID'
        assert client.get(url).json()['fingerprint'] == before['fingerprint']
