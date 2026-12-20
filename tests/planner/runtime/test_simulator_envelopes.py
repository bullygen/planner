"""Canonical simulator data are portable MSB values; the fixtures perform no scientific computation."""

from copy import deepcopy
import json

import pytest

from planner.domain import MissionProject, SimulatorRequestEnvelope, SimulatorResultEnvelope
from planner.domain.simulation import native_result_view, simulator_request
from planner.ports.simulator import SimulatorRequest, SimulationResult, SimulationStatus
from planner.storage.local_project_store import ProjectStore


def request():
    return {'contract_version': '1.0', 'request_id': 'literal', 'simulator': 'laboratory',
            'operation': 'measure', 'payload': {'unit': 's', 'value': None}, 'options': {}}


def test_native_request_roundtrips_through_msb_without_a_simulator(tmp_path):
    raw = request()
    value = SimulatorRequestEnvelope.from_native(raw)
    assert isinstance(value, SimulatorRequestEnvelope) and value.native_dict() == raw
    assert SimulatorRequest.from_envelope(value).to_dict() == raw
    store = ProjectStore(tmp_path)
    project = store.create('portable')
    project.add_item(value)
    store.save(project.name, project)
    restored = store.open(project.name).get_item(value.name)
    assert isinstance(restored, SimulatorRequestEnvelope)
    assert restored.fingerprint() == value.fingerprint() and restored.to_dict() == value.to_dict()
    assert restored.payload['value'] is None
    changed = raw['payload']['unit'] = 'ms'
    assert changed == 'ms' and value.payload['unit'] == 's'


def test_native_result_preserves_status_and_missing_measurements():
    raw = {'ok': False, 'status': 'UNKNOWN', 'run_id': 'unmeasured', 'final_state': {'value': None}}
    value = SimulatorResultEnvelope.from_native(raw, simulator='laboratory')
    assert value.duration_seconds is None and value.final_state['value'] is None
    restored = SimulatorResultEnvelope.from_dict(json.loads(json.dumps(value.to_dict())))
    assert restored.to_dict() == value.to_dict()
    assert SimulationResult.from_envelope(restored).status == SimulationStatus.UNKNOWN
    measured = raw | {'duration_seconds': 0.0}
    assert SimulatorResultEnvelope.from_native(measured, simulator='laboratory').duration_seconds == 0.0
    # Existing values are preserved rather than guessed to mean something else.
    assert SimulationResult(ok=False, status=SimulationStatus.FAILED, run_id='new').duration_seconds is None


def test_result_artifact_is_resolved_from_a_portable_reference(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create('results')
    reference = store.put_artifact(project.name, b'literal output\n', role='trace', media_type='text/plain')
    native = SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id='literal',
                              artifacts={'trace': '/previous-machine/trace'}, duration_seconds=.25)
    result = native.to_envelope(simulator='laboratory', artifact_refs={'trace': reference}, state_units={'elapsed': 's'})
    project.add_item(result)
    store.save(project.name, project)
    restored = store.open(project.name).get_item(result.name)
    adapted = SimulationResult.from_envelope(restored, store=store, project_id=project.name)
    assert adapted.duration_seconds == .25 and adapted.status == SimulationStatus.SUCCESS
    assert adapted.artifacts['trace'] == str(store.artifact_path(project.name, reference))
    assert native_result_view(restored)['artifacts']['trace'] == '/previous-machine/trace'
    assert restored.state_units == {'elapsed': 's'}


@pytest.mark.parametrize('field,value', [('contract_version', '2.0'), ('request_id', ''),
                                        ('payload', {'not_finite': float('nan')}), ('payload', {1: 'not a JSON key'}),
                                        ('unexpected', True)])
def test_request_rejects_incompatible_or_damaged_native_data(field, value):
    from planner.errors import PlannerError
    raw = request() | {field: value}
    with pytest.raises(PlannerError):
        SimulatorRequestEnvelope.from_native(raw)


@pytest.mark.parametrize('field,value', [('unexpected', True), ('contract_version', '2.0'),
                                       ('format_id', 'simulator-request-2.0')])
def test_canonical_request_rejects_unknown_controls(field, value):
    from planner.errors import PlannerError
    raw = SimulatorRequestEnvelope.from_native(request()).to_dict()
    raw[field] = value
    with pytest.raises(PlannerError):
        simulator_request(raw)


def test_capture_preserves_portable_files_after_native_history_is_removed(tmp_path):
    import shutil
    from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
    from planner.plugins.twin.spacecraft.telemetry.transition import native_evidence
    from types import SimpleNamespace
    store = ProjectStore(tmp_path / 'data')
    project = store.create('capture')
    directory = tmp_path / 'native-output'
    directory.mkdir()
    receipt = {'before': {'executable_sha256': 'a' * 64},
               'after': {'executable_sha256': 'a' * 64}, 'inputs_unchanged': True}
    (directory / 'provenance.json').write_text(json.dumps(receipt))
    (directory / 'trace.txt').write_text('literal trace\n')
    result = SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id='fixture', artifacts={
        'run_directory': str(directory), 'provenance': str(directory / 'provenance.json'), 'trace': str(directory / 'trace.txt')})
    envelope = SoapAdapter().capture_result(result, store=store, project_id=project.name)
    assert set(envelope.artifact_refs) == {'provenance', 'trace'}
    assert envelope.artifact_refs['trace'].media_type == 'text/plain'
    project.add_item(envelope)
    store.save(project.name, project)
    shutil.rmtree(directory)
    saved = store.open(project.name).get_item(envelope.name)
    native = saved.native_dict(store=store, project_id=project.name)
    from pathlib import Path
    assert Path(native['artifacts']['trace']).read_text() == 'literal trace\n'
    evidence = native_evidence(SimpleNamespace(provenance={'soap_result': saved}))
    assert evidence['binary_hash'] == 'a' * 64 and evidence['inputs_unchanged'] is True


def test_result_types_are_restored_inside_an_existing_project():
    project = MissionProject(name='nested')
    from planner.domain import DataProduct
    result = SimulationResult(ok=False, status=SimulationStatus.CANCELLED, run_id='cancelled').to_envelope(simulator='laboratory')
    product = DataProduct(name='wrapper', format_id='literal-1.0', provenance={'simulator_result': result})
    project.add_item(product)
    restored = MissionProject.from_dict(deepcopy(project.to_dict()))
    embedded = restored.get_item('wrapper').provenance['simulator_result']
    assert isinstance(embedded, SimulatorResultEnvelope)
    assert native_result_view(embedded)['status'] == 'CANCELLED'


@pytest.mark.parametrize('threshold', [1, 100_000])
def test_foreign_payload_type_names_are_opaque_and_materialization_is_explicit(tmp_path, threshold):
    from planner import MissionPlanner
    from planner.errors import PlannerError
    from planner.storage.payloads import externalize
    raw = request()
    raw['payload'] = {'foreign': {'type': 'ScienceEvaluation', 'inference': {'literal': [1, 2]},
                                 'content_fields': ['inference']}}
    value = SimulatorRequestEnvelope.from_native(raw)
    store = ProjectStore(tmp_path)
    project = store.create('opaque')
    stored = externalize(value, store, project.name, threshold_bytes=threshold)
    project.add_item(stored)
    store.save(project.name, project)
    restored = store.open(project.name).get_item(stored.name)
    if threshold == 1:
        assert restored.payload == {} and restored.payload_refs
        with pytest.raises(PlannerError, match='SIMULATOR_PAYLOAD_NOT_MATERIALIZED'):
            restored.native_dict()
    hydrated = MissionPlanner(store.open(project.name), plugins=(), artifact_store=store).materialize(restored)
    assert hydrated.native_dict() == raw


def test_project_restoration_imports_no_physical_engine(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    import planner
    store = ProjectStore(tmp_path / 'data')
    project = store.create('without-models')
    project.add_item(SimulatorRequestEnvelope.from_native(request()))
    project.add_item(SimulationResult(ok=False, status=SimulationStatus.UNKNOWN, run_id='unknown').to_envelope(simulator='laboratory'))
    from planner.plugins.parameters import ParameterRecord, ParameterRegistry, registry_product
    record = ParameterRecord(parameter_id='unknown_time', label='Неизвестное время', quantity='time', unit='s',
        value=None, parameter_bounds=None, source_kind='unknown', calibration_status='not_available', coverage=('laboratory',),
        model_assumptions=(), source_url_or_ref=None, retrieval_date=None, unknown_reason='Нет измерения')
    passport = registry_product(ParameterRegistry('laboratory', 'laboratory', 1, (record,)))
    project.add_item(passport)
    store.save(project.name, project)
    script = '''
import importlib.abc, sys
class NoModel(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'soap_adapter', 'gds', 'numpy', 'torch', 'ariadna', 'mujoco'}:
            raise AssertionError('Restoration imported a physical engine: ' + fullname)
sys.meta_path.insert(0, NoModel())
sys.path.insert(0, sys.argv[1])
from planner.storage.local_project_store import ProjectStore
from planner.domain import SimulatorRequestEnvelope, SimulatorResultEnvelope
project = ProjectStore(sys.argv[2]).open('without-models')
assert any(isinstance(item, SimulatorRequestEnvelope) for item in project.get_items())
assert any(isinstance(item, SimulatorResultEnvelope) for item in project.get_items())
assert project.get_item('parameter-passport').data['parameters'][0]['value'] is None
'''
    subprocess.run([sys.executable, '-I', '-c', script, str(Path(planner.__file__).parent.parent), str(store.root)],
                   cwd=tmp_path, timeout=10, check=True)


def test_saved_evidence_requires_the_msb_envelope():
    from planner.errors import PlannerError

    assert native_result_view(None) == {}
    with pytest.raises(PlannerError, match='SIMULATOR_RESULT_INVALID'):
        native_result_view({'ok': True, 'status': 'SUCCESS', 'run_id': 'raw'})
    with pytest.raises(PlannerError, match='SIMULATOR_REQUEST_INVALID'):
        SimulatorRequest.from_envelope(request())
