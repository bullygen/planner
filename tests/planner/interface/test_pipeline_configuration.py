"""Общий MSB: сохраняемые шаги и реальный порядок разрешения аргументов."""

import pytest

from planner import MissionPlanner
from planner.domain import DataProduct, PipelineDefinition
from planner.storage.local_project_store import ProjectStore


def test_saved_pipeline_uses_flat_arguments_and_explicit_project_lookup(tmp_path):
    store = ProjectStore(tmp_path / 'data')
    project = store.create('pipeline-settings')
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run')
    ignored = DataProduct(name='ignored', format_id='settings-1.0', data={'value': 8}).to_dict()
    actual = DataProduct(name='settings', format_id='settings-1.0', data={'value': 2}).to_dict()
    steps = {
        'source': {'operation': 'configure', 'obj': None,
                   'attributes': {'entity': ignored}, 'entity': actual},
        'lookup': {'operation': 'inspect', 'obj': None, 'after': ['source'], 'get_item': {'name': 'settings'}},
        'read': {'operation': 'inspect', 'obj': '@lookup', 'get': 'data'},
    }
    definition = planner.configure(project, entity=PipelineDefinition(name='saved-steps', steps=steps).to_dict())
    store.save(project.name, project)
    restored = store.open(project.name)
    saved = restored.get_item(definition.name)
    assert saved.steps == steps
    assert not {'profile', 'fidelity', 'repair_limit'} & saved.to_dict().keys()
    with pytest.raises((TypeError, ValueError)):
        PipelineDefinition.from_dict(saved.to_dict() | {'repair_limit': 2})
    resumed = MissionPlanner(restored, artifact_store=store, run_directory=tmp_path / 'resumed')
    result = resumed.pipeline(saved.steps)
    assert not result.failed and result.of('read') == {'value': 2}
    assert 'ignored' not in {item.name for item in restored.get_items()}
    assert saved.steps == steps
