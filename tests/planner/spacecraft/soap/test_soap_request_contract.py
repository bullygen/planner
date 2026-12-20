"""PDF §10.2, Training §12: JSON envelope с подставным backend, без native физики."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.errors import PlannerError
from soap_adapter.contracts import SimulatorRequest, SimulationResult, SimulationStatus, SimulationIssue
from planner.plugins.twin.spacecraft.soap_adapter import SoapAction
from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
from planner.plugins.twin.spacecraft.soap_adapter.adapter import propagation_request
from soap_adapter.cache import CachedSoapSimulator


@pytest.fixture
def adapter_fixture():
    calls = []
    result = SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id='native-literal', release='v1', commit='a'*40,
        final_state={'quaternion_wxyz': [1., 0., 0., 0.]}, artifacts={'telemetry': '/literal/telemetry'}, duration_seconds=.1)
    def capture(name, *args, **kwargs):
        calls.append((name, args, kwargs))
        return result
    backend = NS(ensure_ready=lambda **kwargs: capture('ensure_ready', **kwargs),
        status=lambda: {'active': {'release': 'v1', 'commit': 'a'*40}},
        validate=lambda *a, **k: capture('validate', *a, **k),
        run=lambda *a, **k: capture('run', *a, **k),
        run_sequence=lambda *a, **k: capture('run_sequence', *a, **k))
    return NS(adapter=SoapAdapter(backend), backend=backend, calls=calls, result=result)


def request(**changes):
    value = {'contract_version': '1.0', 'request_id': 'literal-request', 'simulator': 'soap', 'operation': 'propagate',
             'payload': {'opaque': {'unfamiliar_physics': [1., 2.]}}, 'options': {}}
    value.update(changes)
    return value


def test_convenience_api_keeps_request_identity_actions_and_cancellation(adapter_fixture):
    value = adapter_fixture
    cancelled = lambda: False
    validated = value.adapter.validate({'opaque': True}, native=False)
    assert validated.request_id and value.calls[-1][0] == 'validate'
    assert value.calls[-1][2]['native'] is False
    result = value.adapter.propagate({'opaque': True}, actions=[SoapAction.stop(0., 2.)],
                                     timeout_seconds=4., request_id='api-request', cancelled=cancelled)
    assert result.request_id == 'api-request'
    assert value.calls[-1][0] == 'run_sequence'
    assert value.calls[-1][1][1][0].duration_s == 2.
    assert value.calls[-1][2]['cancelled'] is cancelled
    assert value.adapter.status()['active']['release'] == 'v1'
    with pytest.raises(PlannerError, match='SIMULATOR_OPTIONS_INVALID'):
        value.adapter.propagate({}, actions='stop')


def test_constructing_adapter_does_not_initialize_installation(tmp_path):
    root = tmp_path / 'absent-runtime'
    adapter = SoapAdapter(root=root, data_root=(root) / 'data')
    assert adapter._simulator is None and not root.exists()
    with pytest.raises(PlannerError, match='1838_SOAP_RUNTIME_UNAVAILABLE') as failure:
        adapter.ensure_ready()
    assert 'исполняем' in failure.value.message


def test_generic_request_retains_opaque_physics_and_is_independent():
    source = request(simulator='another-instrument', operation='another-operation')
    model = SimulatorRequest.from_dict(source)
    assert model.to_dict() == source
    source['payload']['opaque']['unfamiliar_physics'].append(3.)
    exported = model.to_dict()
    exported['payload'].clear()
    assert model.payload == {'opaque': {'unfamiliar_physics': [1., 2.]}}


@pytest.mark.parametrize('change,code', [
    ({'extra': True}, '1206_SIMULATOR_REQUEST_INVALID'),
    ({'contract_version': '2.0'}, '1200_SIMULATOR_CONTRACT_UNSUPPORTED'),
    ({'request_id': ''}, '1206_SIMULATOR_REQUEST_INVALID'), ({'simulator': 'other'}, '1201_SIMULATOR_ID_MISMATCH'),
    ({'operation': 'create_session'}, '1203_SIMULATOR_OPERATION_UNSUPPORTED'),
    ({'payload': []}, '1206_SIMULATOR_REQUEST_INVALID'), ({'payload': {'bad': float('nan')}}, '1206_SIMULATOR_REQUEST_INVALID'),
    ({'options': {'timeout_seconds': True}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'options': {'timeout_seconds': 0}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'options': {'timeout_seconds': float('inf')}}, '1206_SIMULATOR_REQUEST_INVALID'),
    ({'options': {'branch': 'master'}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'options': {'actions': None}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'options': {'actions': [{'kind': 'invented'}]}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'operation': 'validate', 'options': {'native': 'true'}}, '1204_SIMULATOR_OPTIONS_INVALID'),
    ({'operation': 'validate', 'options': {'timeout_seconds': 2.}}, '1204_SIMULATOR_OPTIONS_INVALID'),
])
def test_invalid_envelope_never_calls_backend(adapter_fixture, change, code):
    with pytest.raises(PlannerError, match=code):
        adapter_fixture.adapter.run(request(**change))
    assert adapter_fixture.calls == []


@pytest.mark.parametrize('field', ['contract_version', 'request_id', 'simulator', 'operation', 'payload', 'options'])
def test_json_envelope_requires_every_field_before_backend(adapter_fixture, field):
    value = request(); del value[field]
    with pytest.raises(PlannerError, match='1206_SIMULATOR_REQUEST_INVALID'):
        adapter_fixture.adapter.run(value)
    assert adapter_fixture.calls == []


@pytest.mark.parametrize('native', [True, False])
def test_validate_and_capabilities_preserve_actual_operations(adapter_fixture, native):
    data = adapter_fixture
    capabilities = data.adapter.capabilities()
    assert capabilities['operations'] == ['validate', 'propagate']
    assert capabilities['stateful'] is capabilities['checkpoint_restore'] is False
    assert capabilities['installation']['active']['commit'] == 'a'*40
    assert not data.calls
    data.adapter.ensure_ready()
    assert data.calls.pop() == ('ensure_ready', (), {})
    callback = lambda: False
    result = data.adapter.run(request(operation='validate', options={'native': native}), cancelled=callback)
    assert data.calls[0][0] == 'validate' and data.calls[0][2] == {'native': native, 'cancelled': callback}
    assert result.request_id == 'literal-request' and data.result.request_id is None


def test_propagate_without_actions_preserves_payload_modes_and_cancellation(adapter_fixture):
    data = adapter_fixture
    value = request(payload={'attitude_modes': {'original': [1]}})
    original = deepcopy(value)
    callback = lambda: True
    result = data.adapter.run(value, cancelled=callback)
    assert data.calls == [('run', (value['payload'],), {'timeout_seconds': 300., 'cancelled': callback})]
    assert value == original and result.run_id == 'native-literal'
    assert result.native_dict() == {**data.result.to_dict(), 'request_id': 'literal-request'}


def test_explicit_actions_use_existing_mapping_and_replace_empty_sequence(adapter_fixture):
    data = adapter_fixture
    actions = [SoapAction.stop(0, 1), SoapAction.slew(1, 2, [1, 0, 0, 0]), SoapAction.scan(3, 1, [0, 0, .1]), SoapAction.dump(4, 1)]
    model = propagation_request(request()['payload'], actions, timeout_seconds=12.)
    data.adapter.run(model)
    assert data.calls[0][0] == 'run_sequence' and data.calls[0][1][1] == actions
    assert data.calls[0][2]['timeout_seconds'] == 12.
    data.adapter.run(propagation_request({}, [], timeout_seconds=1.))
    assert data.calls[1][0] == 'run_sequence' and data.calls[1][1][1] == []
    from soap_adapter.adapter import propagation_request as native_request
    native = native_request(request()['payload'], actions, timeout_seconds=12.)
    assert data.adapter.run(native).request_id == native.request_id
    assert data.calls[2] == data.calls[0]


@pytest.mark.parametrize('status', list(SimulationStatus))
@pytest.mark.parametrize('symbol', ['LITERAL', '9999_FUTURE'])
def test_result_preserves_failure_status_and_artifacts(adapter_fixture, status, symbol):
    data = adapter_fixture
    result = SimulationResult(ok=status == SimulationStatus.SUCCESS, status=status, run_id='literal',
        issues=(SimulationIssue('error', symbol, 'message', 'description'),), exit_code=3, parent_run_id='parent',
        artifacts={'stderr': '/literal/stderr'})
    data.backend.run = lambda *a, **k: result
    returned = data.adapter.run(request())
    expected = result.to_dict()
    expected['issues'][0].update(code='1612_UNKNOWN_NATIVE_ERROR', source_code=symbol)
    assert returned.native_dict() == {**expected, 'request_id': 'literal-request'}


@pytest.mark.parametrize('status,code', [('UNKNOWN', '1208_SIMULATOR_STATUS_UNSUPPORTED'),
                                        (SimulationStatus.SUCCESS, '1207_SIMULATOR_RESULT_INVALID')])
def test_backend_rejects_bad_status_before_conversion(adapter_fixture, status, code):
    from soap_adapter.contracts import SimulationResult as NativeResult
    adapter_fixture.backend.run = lambda *args, **kwargs: NativeResult(ok=False, status=status, run_id='unconfirmed')
    with pytest.raises(PlannerError, match=code):
        adapter_fixture.adapter.run(request())


def test_backend_cannot_mutate_request_and_invalid_result_is_rejected(adapter_fixture):
    data = adapter_fixture
    model = SimulatorRequest.from_dict(request())
    def mutate(payload, **kwargs):
        payload['opaque'].clear()
        return object()
    data.backend.run = mutate
    with pytest.raises(PlannerError, match='SIMULATOR_RESULT_INVALID'):
        data.adapter.run(model)
    assert model.to_dict() == request()


def test_cached_backend_still_forwards_readiness_preflight_and_raw_payload(adapter_fixture, tmp_path):
    data = adapter_fixture
    adapter = SoapAdapter(CachedSoapSimulator(data.backend, tmp_path / 'cache'))
    adapter.ensure_ready()
    adapter.run(request(operation='validate'))
    adapter.run(request())
    assert [call[0] for call in data.calls] == ['ensure_ready', 'validate', 'run']


def test_request_entry_through_existing_runner_preserves_artifacts(tmp_path):
    """Исполняемый файл пишет две буквальные строки, не моделирует движение."""
    import json
    from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
    from tests.planner.spacecraft.soap.test_soap_execution_contract import payload
    from soap_adapter import SoapSimulator
    (tmp_path / 'data/Files').mkdir(parents=True)
    backend = SoapSimulator(root=tmp_path, lifecycle=FakeLifecycle(tmp_path), data_root=(tmp_path) / 'data')
    adapter = SoapAdapter(backend)
    value = payload()
    table = tmp_path / 'data/Files/EGM96.dat'
    table.write_text('project table')
    value['filenames'] = {'egm_path': table.name}
    validated = adapter.run(request(operation='validate', payload=value))
    legacy = tmp_path / 'original.dat'
    legacy.write_text('explicit native override')
    value['filenames']['input'] = {'egm_path': str(legacy)}
    result = adapter.run(request(request_id='propagate-literal', payload=value,
                                 options={'actions': [], 'timeout_seconds': 3.}))
    assert validated.ok and result.ok and validated.run_id != result.run_id
    assert result.request_id == 'propagate-literal'
    from pathlib import Path
    for run, expected in ((validated, table), (result, legacy)):
        native = json.loads(Path(run.native_artifacts['input']).read_text())
        assert native['filenames']['input']['egm_path'] == str(expected)
    assert all(Path(result.native_artifacts[key]).is_file() for key in ('input', 'result', 'ephemeris', 'telemetry', 'output_info'))
    stored = json.loads(Path(result.native_artifacts['result']).read_text())
    assert stored['run_id'] == result.run_id and stored['execution_mode'] == 'run'
    assert 'request_id' not in stored  # Native history identifies execution; caller ID belongs to response.
