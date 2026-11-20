"""Requirements are immutable contract metadata; providers cannot weaken them."""

import pytest

from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition
from planner.errors import PlannerError
from planner.operations.workflow import PlannerOperation
from planner.ports.operation import OperationDescriptor
from planner.runtime.extensions import ApplicationPlugin
from planner.runtime.pipelines import validate_pipeline


def descriptor(**options):
    return OperationDescriptor(id='lab__bounded', provider_id='lab', provider_version='1.0', role='analysis',
        input_types=(DataProduct,), result_types=(DataProduct,), **options)


def test_dynamic_requirements_extend_fixed_values_without_aliasing():
    original = {'executor': 'podman'}
    contract = descriptor(resource_requirements=original,
        requirements_provider=lambda subject, attributes, context: {'disk_bytes': subject.data['bytes']})
    original['executor'] = 'changed outside descriptor'
    value = contract.execution_requirements(DataProduct(name='input', format_id='size', data={'bytes': 4096}), {})
    assert value == {'executor': 'podman', 'disk_bytes': 4096}
    value['executor'] = 'changed by caller'
    assert contract.resource_requirements == {'executor': 'podman'}
    assert contract.describe()['dynamic_resource_requirements'] is True
    assert 'dynamic_resource_requirements' not in descriptor().describe()


def test_dynamic_requirements_cannot_weaken_a_fixed_boundary():
    contract = descriptor(resource_requirements={'executor': 'podman'},
        requirements_provider=lambda *_: {'executor': 'connected'})
    with pytest.raises(PlannerError, match='OPERATION_REQUIREMENTS_INVALID'):
        contract.execution_requirements(DataProduct(name='input', format_id='plain'), {})


def test_standalone_contract_is_rejected_before_pipeline_dispatch():
    class Bounded(PlannerOperation):
        OPERATION = 'lab__bounded'
        def _lab__bounded_dataproduct(self, obj, attributes):
            pytest.fail('standalone operation reached dispatch')
    contract = descriptor(capabilities={'standalone_job': True})
    plugin = ApplicationPlugin(name='lab', version='1.0', operations=((Bounded, contract),))
    project = MissionProject(name='standalone')
    project.add_item(DataProduct(name='input', format_id='plain'))
    definition = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
        steps={'nested': {'operation': 'lab__bounded', 'obj': '@input'}})
    with MissionPlanner(project, plugins=(plugin,)) as planner, pytest.raises(PlannerError, match='PIPELINE_OPERATION'):
        validate_pipeline(planner, definition, bindings={'input': 'input'})
