"""Installed provider compatibility is checked before resource allocation or physics."""
import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.integration import ApplicationPlugin, EngineFactory


def forbidden(context):
    pytest.fail('An incompatible provider must not construct engines')


@pytest.mark.parametrize('requirement,code', [
    ('>=999', 'PLUGIN_CORE_VERSION_UNSUPPORTED'),
    ('', 'PLUGIN_MANIFEST_INVALID'),
    (None, 'PLUGIN_MANIFEST_INVALID'),
    ('not-a-version-range', 'PLUGIN_MANIFEST_INVALID'),
])
def test_provider_manifest_rejected_before_engine_construction(requirement, code):
    plugin = ApplicationPlugin(name='future-provider', requires_core=requirement,
        engine_factories=(EngineFactory('twin', 'future', forbidden),))
    with pytest.raises(PlannerError, match=code):
        MissionPlanner(MissionProject(name='project'), plugins=(plugin,))


def test_compatible_provider_needs_no_ui_or_http_registration():
    planner = MissionPlanner(MissionProject(name='project'), plugins=(
        ApplicationPlugin(name='compatible', requires_core='>=0.1.0,<0.2'),))
    assert planner.registry.application_plugins()[0].name == 'compatible'
    assert planner.validate_request('inspect', planner.project, {'get': 'name'}) == {'get': 'name'}
    planner.close()
