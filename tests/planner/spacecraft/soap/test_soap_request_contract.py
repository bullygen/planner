"""PDF §10.2, Training §12: JSON envelope с подставным backend, без native физики."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.errors import PlannerError
from planner.ports.simulator import SimulatorRequest, SimulationResult, SimulationStatus, SimulationIssue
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
    assert data.calls.pop() == ('ensure_ready', (), {'force_check': False})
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
    assert result.to_dict() == {**data.result.to_dict(), 'request_id': 'literal-request'}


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


@pytest.mark.parametrize('status', [status for status in SimulationStatus if status != SimulationStatus.UNKNOWN])
def test_result_preserves_failure_status_and_artifacts(adapter_fixture, status):
    data = adapter_fixture
    result = SimulationResult(ok=status == SimulationStatus.SUCCESS, status=status, run_id='literal',
        issues=(SimulationIssue('error', 'LITERAL', 'message', 'description'),), exit_code=3, parent_run_id='parent',
        artifacts={'stderr': '/literal/stderr'})
    data.backend.run = lambda *a, **k: result
    returned = data.adapter.run(request())
    expected = result.to_dict()
    expected['issues'][0].update(code='0000_EXTERNAL_ERROR', source_code='LITERAL')
    assert returned.to_dict() == {**expected, 'request_id': 'literal-request'}


def test_soap_backend_does_not_translate_unsupported_unknown_into_infeasible(adapter_fixture):
    adapter_fixture.backend.run = lambda *args, **kwargs: SimulationResult(
        ok=False, status=SimulationStatus.UNKNOWN, run_id='unconfirmed')
    with pytest.raises(PlannerError, match='SIMULATOR_STATUS_UNSUPPORTED'):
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


def test_transition_oracle_uses_bounded_envelope_without_unverified_memory_cache(adapter_fixture):
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture
    oracle = SoapTransitionOracle(data.backend)
    arguments = dict(start_s=1., duration_grid_s=[3., 1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    payload = {'simulation': {'interval': 259200., 'start_time': '2026-01-01T00:00:00', 'step': .1}}
    before = deepcopy(payload)
    result = oracle.probe(payload, [SoapAction.stop(0., 1.)], [1., 0., 0., 0.], **arguments)
    assert result['feasible'] and result['duration_s'] == 1. and result['result']['request_id']
    assert result['check_level'] == 'native_endpoint_pointing' and not result['physical_transition_confirmed']
    assert result['probe_end_s'] == 2. and result['search_complete']
    assert data.calls[0][1][0]['simulation'] == {**payload['simulation'], 'interval': 1.}
    assert data.calls[1][1][0]['simulation'] == {**payload['simulation'], 'interval': 2.}
    assert payload == before
    assert len(data.calls) == 2 and all(call[0] == 'run_sequence' for call in data.calls)
    assert data.calls[0][1][1] == [SoapAction.stop(0., 1.)]
    assert data.calls[1][1][1] == [SoapAction.stop(0., 1.), SoapAction.stop(1., 1.)]
    assert result['command_kind'] == 'stop' and result['initial_attitude_source'] == 'native_prefix'
    assert result['prefix_result']['ok']
    repeated = oracle.probe(payload, [SoapAction.stop(0., 1.)], [1., 0., 0., 0.], **arguments)
    assert repeated['result']['request_id'] != result['result']['request_id']
    assert len(data.calls) == 4


@pytest.mark.parametrize('change', [
    {'start_s': True}, {'start_s': -1.}, {'start_s': float('nan')},
    {'duration_grid_s': []}, {'duration_grid_s': [0.]}, {'duration_grid_s': [False]},
    {'duration_grid_s': [float('inf')]}, {'tolerance_rad': -1.}, {'tolerance_rad': float('nan')},
    {'timeout_s': 0.}, {'timeout_s': True}, {'timeout_s': float('inf')},
    {'prefix': [SoapAction.stop(0., 2.)]}, {'payload': {}}, {'quaternion_wxyz': [2., 0., 0., 0.]},
])
def test_invalid_transition_request_never_reaches_backend(adapter_fixture, change):
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    args = dict(payload={'simulation': {'interval': 1000.}}, prefix=[SoapAction.stop(0., 1.)],
        quaternion_wxyz=[1., 0., 0., 0.], start_s=1., duration_grid_s=[1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    args.update(change)
    with pytest.raises(PlannerError, match='TRANSITION_PROBE_INVALID'):
        SoapTransitionOracle(adapter_fixture.backend).probe(**args)
    assert not adapter_fixture.calls


def test_probe_grid_is_sorted_and_each_deadline_preserves_original_initial_conditions(adapter_fixture):
    from dataclasses import replace
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture; calls = []
    def run(payload, actions, **kwargs):
        calls.append((deepcopy(payload), actions))
        # Сначала состояние префикса, затем неудачный и успешный сроки манёвра.
        return replace(data.result, final_state={'quaternion_wxyz': [0., 1., 0., 0.] if len(calls) <= 2 else [1., 0., 0., 0.]})
    data.backend.run_sequence = run
    payload = {'simulation': {'interval': 999., 'start_time': '2026-01-01T00:00:00', 'orbit_file': 'original.oem'},
        'spacecraft': {'quaternion': [0., 1., 0., 0.], 'angular_velocity': [0., 0., .1]},
        'control_systems': {'reaction_wheels': {'initial_speed': [1., 2., 3., 4.]}}}
    before = deepcopy(payload)
    report = SoapTransitionOracle(data.backend).probe(payload, [SoapAction.stop(0., 1.)], [1., 0., 0., 0.],
        start_s=1., duration_grid_s=[3., 2., 1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    assert report['duration_s'] == 2. and report['tried_count'] == 2
    assert [call[0]['simulation']['interval'] for call in calls] == [1., 2., 3.]
    assert all(call[0] == {**before, 'simulation': {**before['simulation'], 'interval': end}}
               for call, end in zip(calls, [1., 2., 3.], strict=True))
    assert all(call[1][-1].kind == 'slew' for call in calls[1:])
    assert report['command_kind'] == 'slew'
    assert payload == before


@pytest.mark.parametrize('target', [[1., 0., 0., 0.], [-1., 0., 0., 0.]])
def test_initially_aligned_probe_executes_real_hold_instead_of_zero_axis_slew(adapter_fixture, target):
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture
    payload = {'simulation': {'interval': 1000.}, 'spacecraft': {'quaternion': [1., 0., 0., 0.]}}
    original = deepcopy(payload)
    result = SoapTransitionOracle(data.backend).probe(payload, [], target,
        start_s=0., duration_grid_s=[1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    assert result['feasible'] and result['duration_s'] == 1.
    assert not result['physical_transition_confirmed']
    assert result['command_kind'] == 'stop' and result['initial_attitude_source'] == 'declared_initial_state'
    assert len(data.calls) == 1 and data.calls[0][1][1] == [SoapAction.stop(0., 1.)]
    assert payload == original


def test_initial_alignment_does_not_replace_native_endpoint_evidence(adapter_fixture):
    from dataclasses import replace
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture
    calls = []
    def drifted(payload, actions, **kwargs):
        calls.append(actions)
        return replace(data.result, final_state={'quaternion_wxyz': [0., 1., 0., 0.]})
    data.backend.run_sequence = drifted
    result = SoapTransitionOracle(data.backend).probe(
        {'simulation': {}, 'spacecraft': {'quaternion': [1., 0., 0., 0.]}}, [], [1., 0., 0., 0.],
        start_s=0., duration_grid_s=[1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    assert not result['feasible'] and result['search_complete'] and result['status'] == 'INFEASIBLE'
    assert all(commands[-1].kind == 'stop' for commands in calls) and len(calls) == 2
    assert all(attempt['pointing_error_rad'] > 1e-6 for attempt in result['tried'])


@pytest.mark.parametrize('status,quaternion,expected', [
    (SimulationStatus.TIMEOUT, [1., 0., 0., 0.], 'TIMEOUT'),
    (SimulationStatus.SUCCESS, None, 'OUTPUT_INVALID'),
    (SimulationStatus.SUCCESS, [2., 0., 0., 0.], 'OUTPUT_INVALID'),
])
def test_unconfirmed_prefix_stops_before_a_new_maneuver(adapter_fixture, status, quaternion, expected):
    from dataclasses import replace
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture
    calls = []
    def unconfirmed(payload, actions, **kwargs):
        calls.append(actions)
        return replace(data.result, ok=status == SimulationStatus.SUCCESS, status=status,
                       final_state={'quaternion_wxyz': quaternion})
    data.backend.run_sequence = unconfirmed
    result = SoapTransitionOracle(data.backend).probe({'simulation': {}}, [SoapAction.stop(0., 1.)],
        [1., 0., 0., 0.], start_s=1., duration_grid_s=[1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    assert result['status'] == expected and not result['search_complete'] and not result['feasible']
    assert result['tried'] == [] and calls == [[SoapAction.stop(0., 1.)]]


@pytest.mark.parametrize('status', [SimulationStatus.TIMEOUT, SimulationStatus.CANCELLED,
                                  SimulationStatus.FAILED, SimulationStatus.INPUT_INVALID])
def test_computation_failure_is_not_cached_or_treated_as_completed_search(adapter_fixture, status):
    from dataclasses import replace
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture; calls = []
    def run(*args, **kwargs):
        calls.append(kwargs)
        return replace(data.result, ok=False, status=status) if len(calls) == 1 else data.result
    data.backend.run_sequence = run
    oracle = SoapTransitionOracle(data.backend)
    args = dict(start_s=0., duration_grid_s=[1., 2.], tolerance_rad=1e-6, timeout_s=5.)
    callback = lambda: False
    first = oracle.probe({'simulation': {}}, [], [1., 0., 0., 0.], cancelled=callback, **args)
    assert not first['feasible'] and not first['search_complete'] and first['status'] == status.value
    assert len(calls) == 1 and calls[0]['cancelled'] is callback
    second = oracle.probe({'simulation': {}}, [], [1., 0., 0., 0.], **args)
    assert second['feasible'] and len(calls) == 2


def test_pre_cancelled_probe_never_calls_adapter(adapter_fixture):
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    report = SoapTransitionOracle(adapter_fixture.backend).probe({'simulation': {}}, [], [1., 0., 0., 0.],
        start_s=0., duration_grid_s=[1.], tolerance_rad=1e-6, timeout_s=5., cancelled=lambda: True)
    assert report['status'] == 'CANCELLED' and report['tried'] == []
    assert not adapter_fixture.calls


@pytest.mark.parametrize('quaternion', [None, [2., 0., 0., 0.], [float('nan'), 0., 0., 0.]])
def test_invalid_final_attitude_cannot_be_normalized_into_success(adapter_fixture, quaternion):
    from dataclasses import replace
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle
    data = adapter_fixture
    data.backend.run_sequence = lambda *a, **k: replace(data.result, final_state={'quaternion_wxyz': quaternion})
    report = SoapTransitionOracle(data.backend).probe({'simulation': {}}, [], [1., 0., 0., 0.],
        start_s=0., duration_grid_s=[1.], tolerance_rad=1e-6, timeout_s=5.)
    assert not report['feasible'] and not report['search_complete'] and report['status'] == 'OUTPUT_INVALID'


def test_transition_cache_uses_real_file_validation_and_bounded_input(tmp_path, monkeypatch):
    """Подставной executable пишет две строки; физический SOAP не запускается."""
    import json
    from pathlib import Path
    from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
    from tests.planner.spacecraft.soap.test_soap_execution_contract import payload
    from soap_adapter import SoapSimulator
    from soap_adapter.payload import prepare_payload
    from planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle, SoapTwin
    (tmp_path / 'data/Files').mkdir(parents=True)
    backend = SoapSimulator(root=tmp_path, lifecycle=FakeLifecycle(tmp_path), auto_update=False, data_root=(tmp_path) / 'data')
    base = payload(); base['simulation']['interval'] = 259200.
    prepared, _ = prepare_payload(base, source_dir=tmp_path, run_dir=tmp_path / 'unused', files_dir=tmp_path / 'data/Files')
    assets = [*prepared['filenames']['input'].values(),
              *(prepared.get('geometry', {}).get(k) for k in ('vtk_file', 'hdf5_file', 'vtk_coeffs'))]
    for filename in filter(None, assets):
        path = Path(filename); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('synthetic fixture asset')
    orbit = tmp_path / 'fixture.oem'; orbit.write_text('synthetic orbit')
    base['simulation']['orbit_file'] = str(orbit)
    monkeypatch.chdir(tmp_path)
    table = tmp_path / 'data/Files/EGM96.dat'
    table.write_text('project table')
    (tmp_path / table.name).write_text('unrelated table')
    base['filenames']['egm_path'] = table.name
    cache = CachedSoapSimulator(backend, tmp_path / 'cache')
    oracle = SoapTransitionOracle(cache)
    args = dict(start_s=1., duration_grid_s=[1.], tolerance_rad=1e-6, timeout_s=3.)
    def probe():
        return oracle.probe(base, [SoapAction.stop(0., 1.)], [1., 0., 0., 0.], **args)
    first = probe()
    assert first['feasible'], first
    native_input = json.loads(Path(first['result']['artifacts']['input']).read_text())
    assert native_input['simulation']['interval'] == 2.
    assert native_input['filenames']['input']['egm_path'] == str(table)
    assert base['filenames'] == {'egm_path': table.name}
    files = SoapTwin(cache).scenario_provenance_inputs(NS(config={'soap_payload': base}))
    assert files['filenames.input.egm_path']['path'] == 'Files/EGM96.dat'
    assert base['simulation']['interval'] == 259200.
    (tmp_path / table.name).write_text('new unrelated table')
    second = probe()
    assert cache.last_hit and second['result']['run_id'] == first['result']['run_id']
    table.write_text('updated project table')
    updated = probe()
    assert not cache.last_hit and updated['result']['run_id'] != second['result']['run_id']
    orbit.write_text('changed synthetic orbit')
    third = probe()
    assert not cache.last_hit and third['result']['run_id'] != updated['result']['run_id']
    Path(third['result']['artifacts']['telemetry']).write_text('corrupted output')
    fourth = probe()
    assert not cache.last_hit and fourth['result']['run_id'] != third['result']['run_id']
    # W02: даже не выбранные текущим payload Files/libs входят в модельный hash.
    library = tmp_path / 'libs' / 'fixture-library'
    library.parent.mkdir(exist_ok=True)
    library.write_text('first library bytes')
    fifth = probe()
    assert not cache.last_hit and fifth['result']['run_id'] != fourth['result']['run_id']
    library.write_text('changed library bytes')
    sixth = probe()
    assert not cache.last_hit and sixth['result']['run_id'] != fifth['result']['run_id']
    table.unlink()
    with pytest.raises(PlannerError, match='SOAP_INPUT_INVALID'):
        probe()


def test_request_entry_through_existing_runner_preserves_artifacts(tmp_path):
    """Исполняемый файл пишет две буквальные строки, не моделирует движение."""
    import json
    from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
    from tests.planner.spacecraft.soap.test_soap_execution_contract import payload
    from soap_adapter import SoapSimulator
    (tmp_path / 'data/Files').mkdir(parents=True)
    backend = SoapSimulator(root=tmp_path, lifecycle=FakeLifecycle(tmp_path), auto_update=False, data_root=(tmp_path) / 'data')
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
        native = json.loads(Path(run.artifacts['input']).read_text())
        assert native['filenames']['input']['egm_path'] == str(expected)
    assert all(Path(result.artifacts[key]).is_file() for key in ('input', 'result', 'ephemeris', 'telemetry', 'output_info'))
    stored = json.loads(Path(result.artifacts['result']).read_text())
    assert stored['run_id'] == result.run_id and stored['execution_mode'] == 'run'
    assert 'request_id' not in stored  # Native history identifies execution; caller ID belongs to response.
