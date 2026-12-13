"""PDF §§1.1–2, 4: публичный MSB и HTTP ошибки, без физических движков."""

import msb_arch
import pytest
from msb_arch import Response, ValidationError
from aps_app.adapters.web.api import create_app, operation_value
from planner.errors import PlannerError


@pytest.mark.parametrize('error_type', sorted({name for name in msb_arch.__all__
    if isinstance(getattr(msb_arch, name), type) and issubclass(getattr(msb_arch, name), ValidationError)}
    | {'KeyError', 'ValueError', 'TypeError'}))
def test_public_validation_errors_preserve_client_error_without_exposing_values(error_type):
    """Имена получены из настоящего public API; секретная строка не проходит в HTTP."""
    response = Response(error='private configuration /srv/private', error_type=error_type)
    with pytest.raises(PlannerError) as captured:
        operation_value(response)
    assert captured.value.code == '0511_INPUT_INVALID'
    assert '/srv/private' not in str(captured.value)
    assert captured.value.details['error_type'] == error_type


@pytest.mark.parametrize('error_type', ['RuntimeError', 'HandlerError', 'UnknownPluginError', None])
def test_unknown_and_handler_failures_remain_internal_errors(error_type):
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='private implementation /srv/private', error_type=error_type))
    assert captured.value.code == '0792_OPERATION_FAILED'
    assert '/srv/private' not in str(captured.value)


def test_response_value_and_domain_error_code_keep_the_public_contract():
    assert operation_value(Response(status=True, result={'count': 0})) == {'count': 0}
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='RESOURCE_UNAVAILABLE: Нет ресурса', error_type='PlannerError'))
    assert captured.value.code == '1054_RESOURCE_UNAVAILABLE'
    assert captured.value.details == {'structured_details_available': False}
    for symbol in ('VENDOR.DATA_MISSING', '9876_FUTURE_PROVIDER_ERROR'):
        original = PlannerError(symbol, 'Нет данных прибора')
        with pytest.raises(PlannerError) as transported:
            operation_value(Response(error=str(original), error_type='PlannerError'))
        assert transported.value.message == original.message
        assert transported.value.code == original.code
        assert transported.value.details == {**original.details, 'structured_details_available': False}
        assert str(transported.value) == str(original)


def test_invalid_entity_via_http_does_not_mutate_project(tmp_path):
    """Реальная граница MSB from_dict, Response, HTTP; модели прибора не создаются."""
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
        assert response.json()['code'] == '0511_INPUT_INVALID'
        assert client.get(url).json()['fingerprint'] == before['fingerprint']
