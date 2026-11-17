"""The SDK harness uses the same contracts as actual Python calls, including wrong units."""

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, EngineSpec, MissionProject
from mission_planner.integration import ApplicationPlugin, EngineFactory, ScenarioTask, object_schema
from mission_planner.testing import (
    assert_factory_isolated,
    assert_operation_contract,
    assert_request_rejected,
)


class CalibrateFlux(ScenarioTask):
    TASK = 'calibrate_flux'
    RESULT_TYPES = (DataProduct,)
    PARAMETERS_SCHEMA = object_schema({'factor': {'type': 'number'}, 'unit': {'const': 'Jy'}},
                                     required=('factor', 'unit'))

    def run_dataproduct(self, obj, attributes):
        return self.keep(DataProduct(name='calibrated', format_id='flux-1.0',
            data={'flux_jy': obj.data['flux_jy'] * attributes['factor']}))


def context(task=CalibrateFlux):
    project = MissionProject(name='measurement')
    source = DataProduct(name='sample', format_id='flux-1.0', data={'flux_jy': 2.})
    project.add_item(source)
    return MissionPlanner(project, plugins=(ApplicationPlugin(name='laboratory', tasks=(task,)),)), source


def test_provider_asserts_physical_value_and_canonical_roundtrip():
    planner, source = context()
    def reference(result):
        assert result.format_id == 'flux-1.0' and result.data['flux_jy'] == 6.
    result = assert_operation_contract(planner, 'run_task', source,
        attributes={'task': 'calibrate_flux', 'factor': 3., 'unit': 'Jy'}, verify=reference)
    assert planner.project.get_item(result.name).fingerprint() == result.fingerprint()


@pytest.mark.parametrize('parameters', [
    {'factor': 3.}, {'factor': 3., 'unit': 'm'},
    {'factor': 'three', 'unit': 'Jy'}, {'factor': 3., 'unit': 'Jy', 'extra': True},
])
def test_negative_contract_case_checks_missing_unknown_type_and_unit(parameters):
    planner, source = context()
    assert_request_rejected(planner, 'run_task', source, {'task': 'calibrate_flux', **parameters},
                            code='OPERATION_PARAMETERS_INVALID')


def test_bad_provider_output_is_not_accepted_as_scientific_success():
    class Broken(CalibrateFlux):
        def run_dataproduct(self, obj, attributes):
            return {'invented': 'wrong result type'}
    planner, source = context(Broken)
    assert_request_rejected(planner, 'run_task', source,
        {'task': 'calibrate_flux', 'factor': 3., 'unit': 'Jy'}, code='OPERATION_RESULT_INVALID', execute=True)

    class Partial(Broken):
        def run_dataproduct(self, obj, attributes):
            CalibrateFlux.run_dataproduct(self, obj, attributes)
            return super().run_dataproduct(obj, attributes)
    planner, source = context(Partial)
    assert_request_rejected(planner, 'run_task', source,
        {'task': 'calibrate_flux', 'factor': 3., 'unit': 'Jy'},
        code='OPERATION_RESULT_INVALID', execute=True, unchanged=False)
    saved = [item for item in planner.project.get_items() if item.name != source.name and isinstance(item, DataProduct)]
    assert len(saved) == 1 and saved[0].data == {'flux_jy': 6.}


class IsolatedAdapter:
    def __init__(self, context):
        self.context = context
        self.spec = EngineSpec(name='isolated', kind='twin', plugin_id='isolated',
                               plugin_version='1.0', implementation_digest='a' * 64, scenarios=['laboratory'])


def test_factory_harness_and_singleton_rejection():
    project = MissionProject(name='project')
    declaration = EngineFactory('twin', 'isolated', IsolatedAdapter)
    assert assert_factory_isolated(declaration, project)['plugin_id'] == 'isolated'
    singleton = IsolatedAdapter(None)
    from mission_planner.errors import PlannerError
    with pytest.raises(PlannerError, match='ENGINE_FACTORY_SHARED_INSTANCE'):
        assert_factory_isolated(EngineFactory('twin', 'isolated', lambda context: singleton), project)
