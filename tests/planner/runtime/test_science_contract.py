"""Контракт стороннего L4; буквальные ответы здесь не являются физической моделью."""
from copy import deepcopy

import pytest

from tests.planner.runtime.test_external_twin_check import ContractTwin, schedule
from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry, engine_spec
from planner.runtime.engines.science import run_science
from planner.domain import MissionProject, ScienceEvaluation, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.domain.simulation.science import science_identity
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.rollouts import DirectRollout

SCHEMA = {'type': 'object', 'properties': {'arrays': {'type': 'object', 'required': ['format'],
    'properties': {'format': {'const': 'literal-1'}}}}, 'required': ['arrays']}


class Observation:
    SCENARIOS = ('external-device',)

    def __init__(self):
        self.calls = 0
        self.spec = engine_spec(type(self), 'observation', 'contract-observation', data_schema=deepcopy(SCHEMA))

    def generate(self, execution, seed=42):
        self.calls += 1
        return SyntheticDataset(name='literal-data', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), arrays={'format': 'literal-1'})


class Science:
    SCENARIOS = ('external-device',)

    def __init__(self):
        self.calls = 0
        self.spec = engine_spec(type(self), 'science', 'contract-science', data_schema=deepcopy(SCHEMA))

    def infer(self, dataset):
        self.calls += 1
        return ScienceEvaluation(name='literal-result', metrics={'flux': 1.}, metric_units={'flux': 'Jy'})


def context():
    plan = schedule()
    plan.scenario.profile.observation = 'contract-observation'
    plan.scenario.profile.science = 'contract-science'
    execution = ContractTwin().simulate_nominal(check_schedule(plan))
    registry = EngineRegistry(plugins=())
    observer, science = Observation(), Science()
    registry.register(observer)
    registry.register(science)
    project = MissionProject(name='science-contract')
    project.add_item(execution)
    planner = MissionPlanner(project, registry=registry)
    return (planner, execution, planner.registry.get('observation', observer.spec.plugin_id),
            planner.registry.get('science', science.spec.plugin_id))


@pytest.mark.parametrize('kind,method', [('observation', 'generate'), ('science', 'infer')])
def test_missing_method_is_rejected_at_registration(kind, method):
    engine = Observation() if kind == 'observation' else Science()
    setattr(engine, method, None)
    with pytest.raises(PlannerError, match='SCIENCE_CONTRACT_INVALID'):
        EngineRegistry(plugins=()).register(engine)


def test_invalid_declared_schema_is_rejected_before_computation():
    observer = Observation()
    observer.spec.capabilities['data_schema'] = {'type': 'object', 'required': 'not-a-list'}
    with pytest.raises(PlannerError, match='SCIENCE_CONTRACT_INVALID'):
        EngineRegistry(plugins=()).register(observer)
    assert observer.calls == 0


def test_data_schema_properties_are_not_payload_declarations():
    engine = Observation()
    engine.spec.capabilities['data_schema']['properties']['content_fields'] = {'type': 'array'}
    assert science_identity(engine.spec)


def test_public_pipeline_records_actual_inputs_and_preserves_originals():
    planner, execution, observer, science = context()
    before = execution.to_dict()
    data = planner.synthesize(execution, seed=7)
    result = planner.infer(data)
    assert observer.calls == science.calls == 1
    assert result.metrics == {'flux': 1.}
    assert data.provenance['l4_call']['seed'] == 7
    assert data.provenance['l4_call']['input_identity'] == science_identity(execution)
    assert result.provenance['l4_call']['input_identity'] == science_identity(data)
    assert result.provenance['schedule_hash'] == data.schedule_hash
    assert execution.to_dict() == before


@pytest.mark.parametrize('damage,code', [('type', '0766_OBSERVATION_RESULT_INVALID'),
    ('schedule', '0767_OBSERVATION_RESULT_MISMATCH'), ('scenario', '0767_OBSERVATION_RESULT_MISMATCH'),
    ('schema', '1146_SCIENCE_DATA_INVALID'), ('mutation', '1149_SCIENCE_INPUT_CHANGED')])
def test_invalid_generator_cannot_change_project(damage, code):
    planner, execution, observer, _ = context()
    original = observer.generate
    def generate(source, seed=42):
        result = original(source, seed)
        if damage == 'type':
            return {'records': []}
        if damage == 'schedule':
            result.schedule_hash = 'another-plan'
        if damage == 'scenario':
            result.scenario.horizon_s += 1.
        if damage == 'schema':
            result.arrays['format'] = 'other'
        if damage == 'mutation':
            source.executed_actions = []
        return result
    observer.generate = generate
    before = planner.project.to_dict()
    response = planner.synthesize(execution, raise_on_error=False)
    assert not response.ok and code in response.error
    assert planner.project.to_dict() == before


@pytest.mark.parametrize('damage,code', [('type', '1162_SCIENCE_RESULT_INVALID'), ('nan', '1162_SCIENCE_RESULT_INVALID'),
    ('missing_unit', '1167_SCIENCE_UNIT_MISSING'), ('bad_unit', '1608_UNIT_INVALID'),
    ('schedule', '1163_SCIENCE_RESULT_MISMATCH'), ('mutation', '1149_SCIENCE_INPUT_CHANGED')])
def test_invalid_inference_cannot_change_project(damage, code):
    planner, execution, _, science = context()
    data = planner.synthesize(execution)
    original = science.infer
    def infer(source):
        result = original(source)
        if damage == 'type':
            return {'flux': 1.}
        if damage == 'nan':
            result.metrics['flux'] = float('nan')
        if damage == 'missing_unit':
            result.metric_units = {}
        if damage == 'bad_unit':
            result.metric_units['flux'] = 'unrecognized_dimension'
        if damage == 'schedule':
            result.provenance['schedule_hash'] = 'other'
        if damage == 'mutation':
            source.arrays['format'] = 'changed'
        return result
    science.infer = infer
    before = planner.project.to_dict()
    response = planner.infer(data, raise_on_error=False)
    assert not response.ok and code in response.error
    assert planner.project.to_dict() == before


def test_incompatible_data_rejected_before_scientific_algorithm():
    planner, execution, _, science = context()
    data = planner.synthesize(execution).clone()
    data.arrays['format'] = 'wrong'
    response = planner.infer(data, raise_on_error=False)
    assert not response.ok and '1146_SCIENCE_DATA_INVALID' in response.error
    assert science.calls == 0


def test_unknown_values_and_statuses_are_not_invented_numerical_measurements():
    planner, execution, _, science = context()
    data = planner.synthesize(execution)
    science.infer = lambda source: ScienceEvaluation(name='unknown', metrics={'unmodeled': None, 'status': 'UNKNOWN'})
    result = planner.infer(data)
    assert result.metrics == {'unmodeled': None, 'status': 'UNKNOWN'}
    assert result.metric_units == {}


def test_ensemble_path_uses_the_same_output_contract():
    _, execution, observer, _ = context()
    observer.generate = lambda source, seed=42: {'records': []}
    with pytest.raises(PlannerError, match='OBSERVATION_RESULT_INVALID'):
        DirectRollout().call(observer, 'generate', execution, seed=42)


def test_controlled_caller_does_not_bypass_validation():
    _, execution, observer, _ = context()
    with pytest.raises(PlannerError, match='OBSERVATION_RESULT_INVALID'):
        run_science(observer, 'generate', execution, seed=42, caller=lambda *args, **kwargs: None)


def test_invalid_seed_does_not_call_generator():
    planner, execution, observer, _ = context()
    response = planner.synthesize(execution, seed=True, raise_on_error=False)
    assert not response.ok and '0797_OPERATION_PARAMETERS_INVALID' in response.error
    assert observer.calls == 0


def test_nonfinite_input_rejected_before_external_inference():
    planner, execution, _, science = context()
    data = planner.synthesize(execution).clone()
    data.arrays['invalid_measurement'] = float('nan')
    response = planner.infer(data, raise_on_error=False)
    assert not response.ok and '1150_SCIENCE_INPUT_INVALID' in response.error
    assert science.calls == 0
