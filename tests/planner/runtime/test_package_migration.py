"""Package migration is an explicit copy, without model calls or opaque payload edits."""

import json
from copy import deepcopy

import pytest

from planner.domain import DataProduct, TimeWindow
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


def example(tmp_path):
    store = ProjectStore(tmp_path / 'data')
    project = store.create('original')
    literal = {'type': 'mission_planner.domain.models.TimeWindow', 'name': 'foreign', 'start_s': -10}
    project.add_item(DataProduct(name='payload', format_id='foreign-model', data=literal))
    project.add_item(TimeWindow(name='window', start_s=1., end_s=3.))
    store.save(project.name, project)
    store.put_artifact(project.name, b'epoch_s,flux_jy\n0,1.25\n', role='input', media_type='text/csv')
    return store, project


def test_known_module_alias_is_resolved_without_importing_a_string():
    from planner.storage.package_migration import resolve_type_alias
    assert resolve_type_alias('mission_planner.domain.models.TimeWindow') is TimeWindow
    assert resolve_type_alias('planner.domain.models.TimeWindow') is TimeWindow
    assert resolve_type_alias('TimeWindow') is TimeWindow
    for name in ('os.system', '__import__("os")', 'mission_planner.scenarios.HiddenScenario'):
        with pytest.raises(PlannerError, match='TYPE_ALIAS_UNKNOWN'):
            resolve_type_alias(name)


def test_dry_run_and_copy_preserve_original_and_raw_payload(tmp_path, monkeypatch):
    from planner import MissionPlanner
    from planner.storage.package_migration import migrate_project
    store, project = example(tmp_path)
    source_bytes = (store.project_path(project.name) / 'project.json').read_bytes()
    initial = deepcopy(project.to_dict())

    def forbidden(*args, **kwargs):
        pytest.fail('Data migration instantiated the computational facade')

    monkeypatch.setattr(MissionPlanner, '__init__', forbidden)
    preview = migrate_project(store, 'original', 'migrated', dry_run=True)
    assert preview['schema'] == 'planner-package-migration-1.0'
    assert preview['source_fingerprint'] == project.fingerprint()
    assert preview['wire_format_changed'] is False
    assert not store.project_path('migrated').exists()
    result = migrate_project(store, 'original', 'migrated', dry_run=False)
    migrated = store.open('migrated')
    expected = deepcopy(initial)
    expected['name'] = 'migrated'
    assert migrated.to_dict() == expected
    assert migrated.get_item('payload').data == project.get_item('payload').data
    assert store.open('original').to_dict() == initial
    assert (store.project_path('original') / 'project.json').read_bytes() == source_bytes
    assert result['target_fingerprint'] == migrated.fingerprint()
    from planner.domain import ArtifactRef
    snapshot = ArtifactRef.from_dict(result['source_snapshot'])
    assert store.read_artifact('migrated', snapshot) == source_bytes
    assert store.verify('migrated')['ok']
    saved = json.loads((store.project_path('migrated') / 'files/migrations/package-1.0.json').read_text())
    assert saved == result


def test_corrupt_artifact_or_existing_target_is_not_overwritten(tmp_path):
    from planner.storage.package_migration import migrate_project
    store, _ = example(tmp_path)
    before = store.create('occupied').fingerprint()
    with pytest.raises(PlannerError, match='PROJECT_EXISTS'):
        migrate_project(store, 'original', 'occupied', dry_run=False)
    assert store.open('occupied').fingerprint() == before
    artifact, = (store.project_path('original') / 'objects/sha256').glob('*/*')
    artifact.write_bytes(b'corrupted')
    with pytest.raises(PlannerError, match='ARTIFACT_CORRUPTED'):
        migrate_project(store, 'original', 'new', dry_run=False)
    assert not store.project_path('new').exists()


def test_migration_rejects_unknown_version_and_same_identity(tmp_path):
    from planner.storage.package_migration import migrate_project
    store, _ = example(tmp_path)
    with pytest.raises(PlannerError, match='MIGRATION_VERSION_UNSUPPORTED'):
        migrate_project(store, 'original', 'new', version='future', dry_run=False)
    with pytest.raises(PlannerError, match='MIGRATION_TARGET_REQUIRED'):
        migrate_project(store, 'original', 'original', dry_run=False)
