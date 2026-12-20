"""Portable operation contracts: independent of any instrument or experiment."""

import json
from dataclasses import replace

import pytest

from planner.domain import DataProduct, MissionProject, TimeWindow
from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor, object_schema


def descriptor(**changes):
    fields = {'id': 'laboratory.measure', 'provider_id': 'laboratory', 'provider_version': '1.0',
              'role': 'analysis', 'input_types': (DataProduct,), 'result_types': (DataProduct,),
              'input_formats': ('sensor-1.0',), 'result_formats': ('measurement-1.0',),
              'parameters_schema': object_schema({
                      'duration': {'type': 'number', 'exclusiveMinimum': 0, 'x-unit': 's'},
                      'unit': {'const': 's'},
                      'seed': {'type': 'integer', 'default': 7}}, required=('duration', 'unit'))}
    return OperationDescriptor(**(fields | changes))


def source():
    return DataProduct(name='input', format_id='sensor-1.0', data={'unknown_measurement': None})


def test_normalization_is_repeatable_portable_and_preserves_inputs():
    contract = descriptor()
    obj, attributes = source(), {'duration': 3., 'unit': 's'}
    original = obj.to_dict()
    accepted = contract.validate_request(obj, attributes)
    assert accepted == {'duration': 3., 'unit': 's', 'seed': 7}
    restored = DataProduct.from_dict(json.loads(json.dumps(original)))
    assert contract.validate_request(restored, json.loads(json.dumps(accepted))) == accepted
    assert attributes == {'duration': 3., 'unit': 's'} and obj.to_dict() == original
    assert restored.data['unknown_measurement'] is None

    detector = object_schema({'samples': True, 'unit': {'default': 's'}})
    clock = object_schema({'samples': True, 'unit': {'default': 'ms'}, 'obsolete': False})
    contract = descriptor(parameters_schema=object_schema({
        'detectors': {'type': 'array', 'items': detector}, 'clock': clock}))
    shared = {'samples': [1.]}
    result = contract.validate_request(obj, {'detectors': [shared, shared], 'clock': shared})
    first, second = result['detectors']
    first['samples'].append(2.)
    assert second == {'samples': [1.], 'unit': 's'}
    assert result['clock'] == {'samples': [1.], 'unit': 'ms'} and shared == {'samples': [1.]}
    with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
        contract.validate_request(obj, {'clock': {'obsolete': 1}})


@pytest.mark.parametrize('attributes', [
    {}, {'duration': 3., 'unit': 'ms'}, {'duration': True, 'unit': 's'},
    {'duration': -1., 'unit': 's'}, {'duration': '3', 'unit': 's'},
    {'duration': 3., 'unit': 's', 'module_path': 'untrusted.module'},
    {'duration': float('nan'), 'unit': 's'}, {'duration': 3., 'unit': 's', 'seed': False},
])
def test_invalid_contract_never_calls_provider(attributes):
    called = []
    contract = descriptor(request_validator=lambda *args: called.append(args))
    with pytest.raises(PlannerError):
        contract.validate_request(source(), attributes)
    assert not called


def test_version_type_format_and_capability_are_checked_before_computation():
    def compatible(obj, parameters, context):
        if not context['capabilities'].get('time_series'):
            raise PlannerError('ENGINE_CAPABILITY_UNSUPPORTED', 'Нужна поддержка временного ряда')
    contract = descriptor(request_validator=compatible)
    parameters = {'duration': 3., 'unit': 's'}
    with pytest.raises(PlannerError, match='OPERATION_VERSION_UNSUPPORTED'):
        contract.validate_request(source(), parameters, contract_version='2.0')
    with pytest.raises(PlannerError, match='OPERATION_INPUT_UNSUPPORTED'):
        contract.validate_request(MissionProject(name='project'), parameters)
    with pytest.raises(PlannerError, match='OPERATION_INPUT_UNSUPPORTED'):
        contract.validate_request(DataProduct(name='wrong', format_id='sensor-2.0'), parameters)
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_UNSUPPORTED'):
        contract.validate_request(source(), parameters, context={'capabilities': {}})
    assert contract.validate_request(source(), parameters, context={'capabilities': {'time_series': True}})


def test_result_schema_and_semantics_do_not_turn_unknown_into_zero():
    contract = descriptor(result_schema={'type': 'object', 'properties': {'data': object_schema({
        'value': {'type': ['number', 'null']}, 'unit': {'const': 's'}}, required=('value', 'unit'))}})
    result = DataProduct(name='result', format_id='measurement-1.0', data={'value': None, 'unit': 's'})
    assert contract.validate_result(result, source(), {}) is result
    for bad in ({'value': 1}, {'value': 1, 'unit': 'm'}, {'value': float('inf'), 'unit': 's'}):
        result.data = bad
        with pytest.raises(PlannerError):
            contract.validate_result(result, source(), {})
    with pytest.raises(PlannerError, match='OPERATION_RESULT_INVALID'):
        contract.validate_result({'value': 1}, source(), {})


def test_catalogue_is_serializable_and_cannot_mutate_the_declared_schema():
    schema = object_schema({'sample': {'type': 'integer', 'default': 3}})
    contract = descriptor(parameters_schema=schema)
    schema['properties']['sample']['default'] = 99
    view = json.loads(json.dumps(contract.describe()))
    view['parameters_schema']['properties']['sample']['default'] = 88
    assert contract.validate_request(source(), {}) == {'sample': 3}
    assert view['input_types'] == ['DataProduct']
    assert view['schema_id'] == 'laboratory/laboratory.measure/1.0'


def test_only_unchanged_schema_declarations_can_reuse_a_check(monkeypatch):
    from jsonschema import Draft202012Validator

    checked = []
    original = Draft202012Validator.check_schema

    def observe(schema):
        if 'instrument_serial' in schema.get('properties', {}):
            checked.append(schema)
        original(schema)

    monkeypatch.setattr(Draft202012Validator, 'check_schema', observe)
    schema = object_schema({'instrument_serial': {'type': 'string'}})
    for version in ('1', '2'):
        descriptor(provider_version=version, parameters_schema=schema)
    assert len(checked) == 1
    schema['properties']['instrument_serial']['type'] = 'bad-type'
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_INVALID'):
        descriptor(parameters_schema=schema)
    assert len(checked) == 2


def test_same_verb_can_declare_different_input_contracts():
    contract = descriptor(input_types=(DataProduct, TimeWindow), input_formats=(),
                          parameter_variants={'TimeWindow': object_schema({'count': {'type': 'integer'}},
                                                                         required=('count',))})
    window = TimeWindow(name='window', start_s=0., end_s=1.)
    assert contract.validate_request(window, {'count': 2}) == {'count': 2}
    contract.validate_literals({'count': '@previous'}, deferred=iter(['count']))
    with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
        contract.validate_request(window, {'count': '@previous'})
    with pytest.raises(PlannerError):
        contract.validate_request(window, {'duration': 3., 'unit': 's'})


def test_bad_provider_declarations_and_remote_schema_references_are_rejected():
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_INVALID'):
        descriptor(parameters_schema={'type': 'object'})
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_INVALID'):
        descriptor(parameter_variants={'UnregisteredType': object_schema()})
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_INVALID'):
        replace(descriptor(), task='sample', operation='another_route')
    contract = descriptor(parameters_schema=object_schema({'remote': {'$ref': 'https://invalid.test/schema'}}))
    with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
        contract.validate_request(source(), {'remote': 1})


def test_unified_catalogue_routes_tasks_and_verbs_without_executing_them():
    from planner.runtime.catalogue.operation_catalogue import OperationCatalogue
    verb = descriptor()
    task = descriptor(id='laboratory.sample', task='sample')
    catalogue = OperationCatalogue((verb, task))
    request = {'task': 'sample', 'duration': 2., 'unit': 's'}
    assert catalogue.normalize('run_task', source(), request) == {**request, 'seed': 7}
    assert set(catalogue.describe()) == {verb.id, task.id}
    assert catalogue.resolve('run_task', request).id == task.id
    with pytest.raises(PlannerError, match='OPERATION_DUPLICATE'):
        catalogue.register(task)
    with pytest.raises(PlannerError, match='OPERATION_NAMESPACE_INVALID'):
        catalogue.register(descriptor(id='core.overwrite'), namespace='laboratory')
    with pytest.raises(PlannerError, match='TASK_UNAVAILABLE'):
        catalogue.normalize('run_task', source(), {'task': 'os.system'})
    task.parameters_schema['properties']['seed']['default'] = 99
    assert catalogue.normalize('run_task', source(), request)['seed'] == 7
    catalogue.resolve('run_task', request).parameters_schema['additionalProperties'] = True
    with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
        catalogue.normalize('run_task', source(), {**request, 'unexpected': 1})


def test_msb_facade_pipeline_journal_and_dry_run_share_validation(monkeypatch):
    from msb_arch import Manipulator, RequestJournal, Super

    from planner.runtime.catalogue.operation_catalogue import (
        OperationBoundary,
        OperationCatalogue,
        validate_publication,
    )

    calls = []
    contract = descriptor(id='measure')
    catalogue = OperationCatalogue((contract,))
    obj = source()
    manipulator = Manipulator(managing_object=obj, base_classes=[DataProduct], builtins=False)

    class Measure(Super):
        OPERATION = 'measure'

        def _measure_dataproduct(self, source, attributes):
            calls.append(attributes)
            result = DataProduct(name='result', format_id='measurement-1.0',
                                 data={'value': attributes['duration'], 'unit': attributes['unit']})
            validate_publication(manipulator, result)
            return result

    manipulator.register_operation(Measure(manipulator))
    journal = RequestJournal(fingerprints=True)
    manipulator.add_interceptor(journal)
    manipulator.add_interceptor(OperationBoundary(manipulator, catalogue))
    from unittest.mock import Mock
    lookup = Mock(wraps=catalogue.resolve)
    monkeypatch.setattr(catalogue, 'resolve', lookup)
    accepted = catalogue.normalize('measure', obj, {'duration': 2., 'unit': 's'})
    assert not calls and lookup.call_count == 1
    result = manipulator.measure(obj, **accepted)
    assert lookup.call_count == 2
    assert result.data == {'value': 2., 'unit': 's'} and calls == [accepted]
    invalid = manipulator.measure(obj, duration=2., unit='ms', raise_on_error=False)
    assert not invalid.ok and invalid.error_type == 'PlannerError'
    assert len(calls) == 1 and journal.entries[-1]['status'] is False
    pipeline = manipulator.pipeline({'result': {'operation': 'measure', 'obj': obj,
                                               'duration': 2., 'unit': 's'}})
    assert pipeline.output.to_dict() == result.to_dict()
    assert calls == [accepted, accepted]


def test_invalid_output_cannot_cross_publication_boundary():
    from msb_arch import Manipulator, Super

    from planner.runtime.catalogue.operation_catalogue import (
        OperationBoundary,
        OperationCatalogue,
        validate_publication,
    )

    published = []
    obj = source()
    manipulator = Manipulator(managing_object=obj, base_classes=[DataProduct], builtins=False)

    class Invalid(Super):
        OPERATION = 'measure'

        def _measure_dataproduct(self, source, attributes):
            result = DataProduct(name='bad', format_id='wrong-version')
            validate_publication(manipulator, result)
            published.append(result)
            return result

    manipulator.register_operation(Invalid(manipulator))
    manipulator.add_interceptor(OperationBoundary(manipulator, OperationCatalogue((descriptor(id='measure'),))))
    response = manipulator.measure(obj, duration=2., unit='s', raise_on_error=False)
    assert not response.ok and '0801_OPERATION_RESULT_INVALID' in response.error
    assert not published


def test_real_planning_verbs_preserve_results_through_the_declared_boundary():
    from planner import MissionPlanner
    from planner.runtime.catalogue.operation_catalogue import OperationBoundary, OperationCatalogue
    from planner.operations.contracts import planning_contracts
    from tests.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=1)
    project = MissionProject(name='contract-control')
    project.add_item(intent)
    planner = MissionPlanner(project)
    baseline = planner.evaluate(intent).to_dict()
    catalogue = OperationCatalogue(planning_contracts())
    planner.add_interceptor(OperationBoundary(planner, catalogue))
    assert planner.evaluate(intent).to_dict() == baseline
    before = project.to_dict()
    invalid = planner.evaluate(intent, python_module='untrusted', raise_on_error=False)
    assert not invalid.ok and '0797_OPERATION_PARAMETERS_INVALID' in invalid.error
    assert project.to_dict() == before
    wrong_profile = intent.clone()
    wrong_profile.snapshot.profile.scheduler = 'uninstalled'
    with pytest.raises(PlannerError, match='ENGINE_UNAVAILABLE'):
        catalogue.normalize('evaluate', wrong_profile, {}, context=planner)
    assert project.to_dict() == before


def test_data_product_checks_identical_schema_once_but_always_checks_the_data(monkeypatch):
    from jsonschema import Draft202012Validator
    from msb_arch import ValidationError

    checks = []
    original = Draft202012Validator.check_schema

    def observe(schema):
        checks.append(schema)
        original(schema)

    monkeypatch.setattr(Draft202012Validator, 'check_schema', observe)
    schema = {'type': 'object', 'required': ['calibration_sample']}
    item = DataProduct(name='sample', format_id='probe', data={'calibration_sample': 3}, data_schema=schema)
    assert DataProduct.from_dict(item.to_dict()).to_dict() == item.to_dict()
    with pytest.raises(ValidationError):
        item.set({'data': {}})
    assert len(checks) == 1
    assert item.data == {'calibration_sample': 3}
    schema['required'].append('missing')
    with pytest.raises(ValidationError):
        DataProduct(name='new', format_id='probe', data=item.data, data_schema=schema)
    with pytest.raises(ValidationError):
        item.set({'data_schema': {'type': 'unsupported'}})
    with pytest.raises(ValidationError):
        item.set({'data_schema': {'$ref': 'https://example.invalid/sensor'}})


def test_msb_rejects_integral_float_before_dispatch():
    from planner import MissionPlanner
    from tests.fixtures.antenna import demo_intent

    planner = MissionPlanner(MissionProject(name='admission'))
    with pytest.raises(PlannerError, match='REPAIR_LIMIT_INVALID'):
        planner.validate_request('evaluate', demo_intent(scan_count=1), {'repair_limit': 2.0})


def test_snapshot_handler_receives_the_checked_json_before_and_after_transport(tmp_path):
    from planner import MissionPlanner
    from planner.ports import ApplicationPlugin
    from planner.ports.tasks import ProjectTask

    seen = []

    class Sample(ProjectTask):
        TASK = 'sample'
        READ_ONLY = True
        PARAMETERS_SCHEMA = object_schema({'inputs': {'type': 'array', 'items': {'type': 'string'}},
                                           'model': {'type': 'object'}})
        INPUT_FORMATS = {'dataproduct': ('sensor-1.0',)}
        RESULT_TYPES = (dict,)

        def run_dataproduct(self, obj, attributes):
            seen.append(attributes)
            return attributes

    planner = MissionPlanner(MissionProject(name='sample'), plugins=(ApplicationPlugin(name='lab', tasks=(Sample,)),))
    for values in [(tmp_path,), [str(tmp_path)]]:
        result = planner.run_task(source(), task='sample', inputs=values, model=source())
        assert result['inputs'] == [str(tmp_path)]
        assert isinstance(result['model'], DataProduct)
    for obj, values in [(DataProduct(name='other', format_id='not-a-sensor'), []), (source(), [3])]:
        assert not planner.run_task(obj, task='sample', inputs=values, raise_on_error=False).ok
    assert len(seen) == 2


@pytest.mark.parametrize('kind, field, value', [
    ('BlockContract', 'min_margin_summary', {'margin': 3}),
    ('ConstraintCoverageReport', 'evidence_scope', 'other'),
    ('TrainingInstances', 'instances', [{'instance_id': 'hidden'}]),
])
def test_unrecognized_fields_cannot_shadow_the_saved_contract(kind, field, value):
    from planner import domain
    model = getattr(domain, kind)
    record = model(name='check').to_dict()
    assert field not in record
    with pytest.raises((TypeError, ValueError)):
        model.from_dict({**record, field: value})


def test_operation_metadata_uses_declared_schemas_only():
    from planner.ports import ApplicationPlugin
    with pytest.raises(TypeError):
        ApplicationPlugin(name='lab', operation_defaults=lambda: {})
    with pytest.raises(TypeError):
        descriptor(failure_codes=('INVENTED',))
    assert 'failure_codes' not in descriptor().describe()
