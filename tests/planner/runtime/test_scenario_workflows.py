"""User-authored MSB graphs replace per-experiment Python workflow callbacks."""
from dataclasses import replace

import pytest

from planner import MissionPlanner
from planner.workflow import validate_pipeline
from planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition
from planner.domain.jobs.run_outputs import dependent_outputs
from planner.errors import PlannerError
from planner.integration import ApplicationPlugin, OperationDescriptor, PlannerOperation, object_schema


class Scale(PlannerOperation):
    OPERATION = 'laboratory__scale'

    def _laboratory__scale_dataproduct(self, obj, attributes):
        if attributes['factor'] == 0:
            raise PlannerError('LAB_INVALID_FACTOR', 'Нулевой коэффициент запрещён моделью')
        return self.keep(DataProduct(name='scaled', format_id='lab-1.0',
                                     data={'value': obj.data['value'] * attributes['factor']}))


CONTRACT = OperationDescriptor(id=Scale.OPERATION, provider_id='laboratory', provider_version='0.1.0',
    role='analysis', input_types=(DataProduct,), result_types=(DataProduct,), execution_kind='worker',
    parameters_schema=object_schema({'factor': {'type': 'number'}}, required=('factor',)))


def graph(steps):
    return PipelineDefinition(name='experiment', profile=EngineProfile(name='explicit-inputs'), steps=steps)


def setup(*, trainer=False):
    project = MissionProject(name='laboratory')
    project.add_item(DataProduct(name='input', format_id='lab-1.0', data={'value': 3}))
    plugin = ApplicationPlugin(name='laboratory', operations=((Scale,
        replace(CONTRACT, execution_kind='trainer') if trainer else CONTRACT),))
    return MissionPlanner(project, plugins=(plugin,))


def test_saved_graph_restores_and_composes_values_without_scenario_code():
    planner = setup()
    original = planner.project.get_item('input').to_dict()
    definition = PipelineDefinition.from_dict(graph({
        'amount': {'operation': 'inspect', 'obj': '@input', 'get': 'data'},
        'scaled': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': '@amount.value'},
        'read': {'operation': 'inspect', 'obj': '@scaled', 'get': 'data'},
    }).to_dict())
    result = planner.run_pipeline(definition, bindings={'input': 'input'})
    assert result.data['status'] == 'COMPLETE'
    assert result.data['steps']['read']['output']['value'] == {'value': 9}
    assert planner.project.get_item('input').to_dict() == original
    output = result.data['steps']['scaled']['output']
    assert planner.project.get_item(output['name']).fingerprint() == output['fingerprint']
    assert result.provenance['definition']['steps'] == definition.steps
    assert [row['step'] for row in dependent_outputs(result, 'amount')] == ['scaled', 'read']


def test_failure_skips_dependent_branch_and_preserves_independent_results():
    planner = setup()
    result = planner.run_pipeline(graph({
        'broken': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 0},
        'dependent': {'operation': 'inspect', 'obj': '@broken', 'get': 'data'},
        'independent': {'operation': Scale.OPERATION, 'obj': '@broken.input', 'factor': 2},
    }), bindings={'input': 'input', 'broken.input': 'input'})
    rows = result.data['steps']
    assert result.data['status'] == 'FAILED'
    assert [row['status'] for row in rows.values()] == ['FAILED', 'SKIPPED', 'COMPLETE']
    assert 'LAB_INVALID_FACTOR' in rows['broken']['error']
    # The complete input name takes precedence over a step followed by a field.
    assert dependent_outputs(result, 'broken') == []
    assert planner.project.get_item(rows['independent']['output']['name']).data == {'value': 6}


@pytest.mark.parametrize('bad,code', [
    ({'operation': Scale.OPERATION, 'obj': '@missing', 'factor': 2}, '0883_PIPELINE_REFERENCE'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2, 'typo': True}, '0797_OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 'wrong'}, '0797_OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input'}, '0797_OPERATION_PARAMETERS_INVALID'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': float('nan')}, '0880_PIPELINE_INVALID'),
    ({'operation': 'save', 'obj': '@input', 'path': '/tmp/should-never-exist'}, '0881_PIPELINE_OPERATION'),
    ({'operation': 'run_pipeline', 'obj': '@input'}, '0881_PIPELINE_OPERATION'),
    ({'operation': Scale.OPERATION, 'obj': '@input', 'factor': 1, 'after': 'late'}, '0878_PIPELINE_CYCLE'),
])
def test_invalid_late_step_is_rejected_before_early_publication(bad, code):
    planner = setup()
    before = planner.project.to_dict()
    definition = graph({'early': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2}, 'late': bad})
    with pytest.raises(PlannerError, match=code):
        planner.validate_request('run_pipeline', definition, {'bindings': {'input': 'input'}})
    assert planner.project.to_dict() == before


def test_same_graph_selects_trainer_by_declared_operations():
    planner = setup(trainer=True)
    definition = graph({'trained': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2}})
    with pytest.raises(PlannerError, match='PIPELINE_QUEUE'):
        validate_pipeline(planner, definition, bindings={'input': 'input'})
    assert planner.run_training_pipeline(definition, bindings={'input': 'input'}).data['status'] == 'COMPLETE'


def test_public_workflow_inspection_keeps_the_declared_queue_and_nested_operation():
    from planner.workflow import request_operations, pipeline_operation
    planner = setup(trainer=True)
    definition = graph({'trained': {'operation': Scale.OPERATION, 'obj': '@input', 'factor': 2}})
    command = pipeline_operation(planner.operation_catalogue, definition.steps)
    planner.project.add_item(definition)
    before = planner.project.to_dict()
    contracts = request_operations(planner, command, definition.name, {'bindings': {'input': 'input'}})
    assert [contract.operation for contract in contracts] == ['run_training_pipeline', Scale.OPERATION]

    # A provider may implement the pipeline verb and supply its own validator.
    # An unmaterialized step must still pass the caller's access check.
    from planner.operations.pipelines import RunTrainingPipeline
    override = replace(contracts[0], provider_id='laboratory', provider_version='0.1.0', request_validator=None)
    plugin = ApplicationPlugin(name='laboratory', version='0.1.0',
                               operations=((RunTrainingPipeline, override), (Scale, contracts[1])))
    def check(contract):
        if contract.operation == Scale.OPERATION:
            raise PlannerError('PROJECT_FORBIDDEN', 'Insufficient permission')
    with MissionPlanner(planner.project, plugins=(plugin,)) as local:
        with pytest.raises(PlannerError, match='PIPELINE_REFERENCE'):
            local.validate_request(command, definition, {})
    with MissionPlanner(planner.project, plugins=(plugin,), operation_guard=check) as restricted:
        with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
            restricted.validate_request(command, definition, {'bindings': {'input': 'input'}})
    assert planner.project.to_dict() == before
