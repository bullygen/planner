"""One installed operation declaration is enough for MSB, queue and generic HTTP."""

import pytest
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.integration import ApplicationPlugin, PlannerOperation
from tests.fixtures.operation_plugins import CONTRACT, Double


def test_installed_namespace_and_required_descriptors_cannot_be_bypassed():
    from dataclasses import replace
    class Unknown(PlannerOperation):
        OPERATION = 'undeclared'
    bad = ApplicationPlugin(name='laboratory', operations=((Unknown, replace(CONTRACT, id='undeclared')),))
    with pytest.raises(PlannerError, match='OPERATION_NAMESPACE_INVALID'):
        MissionPlanner(MissionProject(name='bad'), plugins=(bad,))
    hidden = ApplicationPlugin(name='laboratory', configure_planner=lambda planner: planner.register_operation(Double(planner)))
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_REQUIRED'):
        MissionPlanner(MissionProject(name='hidden'), plugins=(hidden,))
    planner = MissionPlanner(MissionProject(name='manual'), plugins=())
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_REQUIRED'):
        planner.register_operation(Double(planner))
    planner.register_operation(Double(planner), descriptor=CONTRACT)
    assert planner.get_catalogue()['public_operations'][Double.OPERATION]['provider_id'] == 'laboratory'


def test_grouped_verbs_keep_typed_catalogue_and_publish_under_their_own_names():
    from dataclasses import replace
    from planner.domain import DataProduct

    class Arithmetic(PlannerOperation):
        VERBS = {'laboratory__sum': 'Добавить', 'laboratory__multiply': 'Умножить'}

        def _laboratory__sum_dataproduct(self, obj, attributes):
            return self.keep(DataProduct(name=self.OPERATION, format_id='laboratory-result-1.0',
                                         data={'value': obj.data['value'] + attributes['factor']}))

        def _laboratory__multiply_dataproduct(self, obj, attributes):
            return self.keep(DataProduct(name=self.OPERATION, format_id='laboratory-result-1.0',
                                         data={'value': obj.data['value'] * attributes['factor']}))

    plugin = ApplicationPlugin(name='laboratory', operations=tuple(
        (Arithmetic, replace(CONTRACT, id=name)) for name in Arithmetic.VERBS))
    item = DataProduct(name='input', format_id='laboratory-input-1.0', data={'value': 3})
    with MissionPlanner(MissionProject(name='arithmetic'), plugins=(plugin,)) as planner:
        assert planner.laboratory__sum(item).data['value'] == 5
        assert planner.laboratory__multiply(item).data['value'] == 6
        assert planner.laboratory__sum(item, factor=4).data['value'] == 7
        catalogue = planner.get_catalogue()
        for verb, description in Arithmetic.VERBS.items():
            assert catalogue['public_operations'][verb]['schema_id'] == f'laboratory/{verb}/{CONTRACT.contract_version}'
            assert catalogue['public_operations'][verb]['description'] == description
            assert catalogue['operations'][verb]['dataproduct']['accepts'] == ['factor']
