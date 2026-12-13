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
    bad = ApplicationPlugin(name='laboratory', operations=((Unknown, replace(CONTRACT, id='undeclared', operation='undeclared')),))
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
