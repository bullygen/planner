"""Installed provider compatibility is checked before resource allocation or physics."""
import pytest

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.integration import ApplicationPlugin, EngineFactory


def forbidden(context):
    pytest.fail('An incompatible provider must not construct engines')


@pytest.mark.parametrize('requirement,code', [
    ('>=999', '0893_PLUGIN_CORE_VERSION_UNSUPPORTED'),
    ('', '0899_PLUGIN_MANIFEST_INVALID'),
    (None, '0899_PLUGIN_MANIFEST_INVALID'),
    ('not-a-version-range', '0899_PLUGIN_MANIFEST_INVALID'),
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


def test_entry_point_generations_deduplicate_same_provider(monkeypatch):
    from types import SimpleNamespace
    from planner.runtime import extensions
    plugin = ApplicationPlugin(name='test.provider')
    entry = SimpleNamespace(name='provider', value='test_provider:plugin', load=lambda: plugin)
    requested = []

    def discover(*, group):
        requested.append(group)
        return [entry]

    monkeypatch.setattr(extensions, 'entry_points', discover)
    found = extensions.installed_plugins()
    assert [item.name for item in found].count('test.provider') == 1
    assert requested == ['planner.plugins', 'mission_planner.plugins']


def test_conflicting_legacy_provider_is_rejected(monkeypatch):
    from types import SimpleNamespace
    from planner.runtime import extensions
    current = ApplicationPlugin(name='test.provider', version='2.0')
    legacy = ApplicationPlugin(name='test.provider', version='1.0')

    def discover(*, group):
        return [SimpleNamespace(name='provider', value='test_provider:plugin',
                                load=lambda: current if group == 'planner.plugins' else legacy)]

    monkeypatch.setattr(extensions, 'entry_points', discover)
    with pytest.raises(PlannerError, match='PLUGIN_PROVIDER_CONFLICT'):
        extensions.installed_plugins()
