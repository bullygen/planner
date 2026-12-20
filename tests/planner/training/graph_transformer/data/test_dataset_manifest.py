"""Training §43: готовые малые записи; без генератора задач, solver, L3/L4/train."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from planner.domain import EngineSpec
from planner.errors import PlannerError
from planner.plugins.training.core.storage import by_role, publish_json, publish_records, read_json
from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from planner.plugins.training.graph_transformer.data.manifests import (
    finalize_manifest,
    source_metadata,
    validate_dataset_manifest,
)
from planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    NODE_FEATURES,
)
from planner.storage.local_project_store import digest


def engine_profiles(version='1.0'):
    return {kind: EngineSpec(name='fixture-' + kind, kind=kind, plugin_version=version,
                implementation_digest=digest([kind, version]), domains=['laboratory']).to_dict()
            for kind in ('twin', 'observation', 'science')}


def test_complete_manifest_counts_all_inputs_and_uses_saved_engine_versions(manifest_factory):
    planner, make = manifest_factory
    dataset, teachers = make()
    manifest = validate_dataset_manifest(dataset.manifest)
    assert manifest['instance_count'] == 3 and manifest['episode_count'] == 3
    assert manifest['expensive_rollout_count'] == 1 and manifest['statistics']['full_native_calls'] == 0
    assert manifest['splits'] == {'train': 2, 'test': 1}
    assert manifest['statistics']['normalization']['node']['count'] == 1
    assert manifest['statistics']['normalization']['node']['mean'] == [0.]*len(NODE_FEATURES)
    assert manifest['domain_versions']['model_schema'] == ['1.0']
    assert manifest['domain_versions']['graph_schema'] == [FEATURE_SCHEMA]
    assert set(manifest['domain_versions']) == {'model_schema', 'graph_schema', 'constraint_model', 'resource_model'}
    assert datetime.fromisoformat(manifest['created_at']).utcoffset().total_seconds() == 0
    assert len(manifest['simulators']) == 1 and len(manifest['l4_generators']) == 2
    assert manifest['simulators'][0]['selection'] == 'configured'
    assert manifest['simulators'][0]['splits'] == ['ood_test', 'test', 'train']
    assert manifest['simulators'][0]['implementation_digest'] == engine_profiles()['twin']['implementation_digest']
    # Повтор в том же run сохраняет первую дату/ID и не теряет ни одного поля.
    assert planner.build_dataset(teachers, max_pairs_per_instance=0).to_dict() == dataset.to_dict()
    assert read_json(planner, by_role(dataset, 'dataset-manifest')) == manifest
    before = deepcopy(manifest)
    returned = finalize_manifest(planner, manifest)
    returned['simulators'][0]['version'] = 'caller mutation'
    assert manifest == before


def test_engine_capture_uses_only_selected_profiles_without_execution():
    from tests.fixtures.dataset import fixture_registry, make_input
    from contextlib import closing
    from unittest.mock import patch
    with closing(fixture_registry()) as registry, patch.object(registry, 'resolve', wraps=registry.resolve) as resolve:
        planner = NS(registry=registry)
        intent, record = make_input(planner)
        assert [call.args[0] for call in resolve.call_args_list] == ['scheduler', 'twin']
        assert set(record['engine_profiles']) == {'scheduler', 'twin'}
        resolve.reset_mock()
        intent.snapshot.profile.observation = 'fixture-observation'
        intent.snapshot.profile.science = 'fixture-science'
        record = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
        assert [call.args[0] for call in resolve.call_args_list] == ['scheduler', 'twin', 'observation', 'science']
        assert record['engine_profiles']['twin'] == engine_profiles()['twin']


def test_required_manifest_fields_cannot_disappear(manifest_factory):
    required = {
        'schema_version', 'dataset_id', 'created_at', 'instance_count', 'episode_count',
        'expensive_rollout_count', 'sources', 'splits', 'feature_schema', 'action_schema',
        'domain_versions', 'simulators', 'l4_generators', 'random_seeds', 'sampling_policy',
        'statistics', 'hashes', 'head_label_sources',
    }
    with pytest.raises(PlannerError, match='0245_DATASET_MANIFEST_INVALID') as error:
        validate_dataset_manifest({})
    assert sorted(error.value.details['paths']) == [[key] for key in sorted(required)]
    _, make = manifest_factory
    dataset, _ = make()
    manifest = deepcopy(dataset.manifest)
    del manifest['statistics']
    with pytest.raises(PlannerError, match='0245_DATASET_MANIFEST_INVALID') as error:
        validate_dataset_manifest(manifest)
    assert error.value.details['paths'] == [['statistics']]


@pytest.mark.parametrize('change', ['hash', 'counts', 'sources', 'nonfinite', 'date', 'calendar', 'timezone', 'measured', 'statistics', 'engine'])
def test_manifest_rejects_corruption_and_inconsistent_statistics(manifest_factory, change):
    _, make = manifest_factory
    dataset, _ = make()
    manifest = deepcopy(dataset.manifest)
    if change == 'hash': manifest['dataset_id'] = '0'*64
    elif change == 'counts': manifest['episode_count'] += 1
    elif change == 'sources': manifest['sources']['fixture'] += 1
    elif change == 'nonfinite': manifest['statistics']['normalization']['node']['mean'][0] = float('nan')
    elif change == 'date': manifest['created_at'] = 'yesterday'
    elif change == 'calendar': manifest['created_at'] = '2026-02-30T00:00:00Z'
    elif change == 'timezone': manifest['created_at'] = '2026-02-28T00:00:00'
    elif change == 'measured': manifest['statistics']['measured_by_split'] = {'ood_test': 1}
    elif change == 'statistics': manifest['statistics']['prefix_count'] = 999
    else: manifest['simulators'][0]['kind'] = 'science'
    if change != 'hash' and change != 'nonfinite':
        manifest['dataset_id'] = digest({key: value for key, value in manifest.items() if key != 'dataset_id'})
    with pytest.raises(PlannerError, match='DATASET_MANIFEST_(INVALID|MISMATCH)'):
        validate_dataset_manifest(manifest)


@pytest.mark.parametrize('damage', ['missing', 'profile', 'incomplete', 'domains', 'versions'])
def test_missing_source_metadata_is_not_replaced_with_current_installation(manifest_factory, damage):
    planner, make = manifest_factory
    _, teachers = make()
    from planner.plugins.training.core.storage import iter_records
    row = next(iter(iter_records(planner, teachers.instances_ref)))
    instance = read_json(planner, row['reference'])
    if damage == 'missing': del instance['engine_profiles']
    elif damage == 'incomplete': del instance['engine_profiles']['twin']['plugin_version']
    elif damage == 'domains': instance['engine_profiles']['twin']['domains'] = None
    elif damage == 'versions': instance['domain_versions'] = ['wrong']
    else: instance['engine_profiles']['twin']['name'] = 'another'
    ref = publish_json(planner, 'training-instance', instance)
    index, _ = publish_records(planner, 'instances-index', [{**row, 'reference': ref.to_dict()}])
    expected = '0251_DATASET_SOURCE_METADATA_MISSING' if damage == 'missing' else '0250_DATASET_SOURCE_METADATA_INVALID'
    with pytest.raises(PlannerError, match=expected):
        source_metadata(planner, index)


def test_aggregation_preserves_both_versions_and_holdout_metadata(manifest_factory):
    planner, make = manifest_factory
    base, _ = make(unused=False)
    delta, _ = make(prefix='delta', splits=('train',), version='2.0', unused=False)
    original = deepcopy((base.to_dict(), delta.to_dict()))
    result = planner.merge_datasets(base, delta=delta)
    manifest = validate_dataset_manifest(result.manifest)
    assert manifest['instance_count'] == 3 and manifest['episode_count'] == 5
    assert manifest['splits'] == {'train': 4, 'test': 1}
    assert manifest['statistics']['normalization']['node']['count'] == 2
    assert {engine['version'] for engine in manifest['simulators']} == {'1.0', '2.0'}
    assert len(manifest['l4_generators']) == 4
    assert manifest['parent_datasets'] == [base.manifest['dataset_id'], delta.manifest['dataset_id']]
    assert (base.to_dict(), delta.to_dict()) == original
    assert planner.merge_datasets(base, delta=delta).to_dict() == result.to_dict()


def test_manifest_and_source_versions_survive_project_transfer(manifest_factory, tmp_path):
    planner, make = manifest_factory
    dataset, _ = make()
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    archive = store.export_bundle(planner.project.name, tmp_path / 'bundle.tar.gz')
    copied = store.import_bundle('copied', archive)
    restored = copied.get_item(dataset.name)
    assert restored.manifest == dataset.manifest
    assert read_json(NS(artifact_store=store, project=copied), by_role(restored, 'dataset-manifest')) == dataset.manifest


def test_bad_manifest_is_rejected_before_training_allocates_model(manifest_factory, monkeypatch):
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, make = manifest_factory
    dataset, _ = make()
    del dataset.manifest['created_at']
    def forbidden(*args, **kwargs):
        pytest.fail('Model allocation must not be reached')
    monkeypatch.setattr(learning, 'PlannerNetwork', forbidden)
    with pytest.raises(PlannerError, match='DATASET_MANIFEST_INVALID'):
        learning.train_model(planner, dataset, {})


def test_declared_index_hash_must_match_dataset_references(manifest_factory):
    from planner.plugins.training.graph_transformer.data.manifests import validate_dataset_artifacts
    planner, make = manifest_factory
    dataset, _ = make()
    validate_dataset_artifacts(dataset)
    changed = deepcopy(dataset.manifest)
    changed['hashes']['instances-index'] = '0'*64
    dataset.manifest = finalize_manifest(planner, changed)
    with pytest.raises(PlannerError, match='DATASET_ARTIFACT_MISMATCH'):
        validate_dataset_artifacts(dataset)


def test_changed_episode_changes_manifest_identity_and_keeps_original(manifest_factory):
    from planner.plugins.training.core.storage import iter_records
    planner, make = manifest_factory
    original, teacher = make()
    before = deepcopy(original.to_dict())
    rows = list(iter_records(planner, by_role(teacher, 'plans-index')))
    episode = read_json(planner, rows[0]['reference'])
    episode['metrics']['duration_s'] += .25
    episode['plan'][0]['duration_s'] += .25
    rows[0]['reference'] = publish_json(planner, 'fixture-episode', episode).to_dict()
    reference, _ = publish_records(planner, 'plans-index', rows)
    changed = teacher.clone(); changed.artifacts = [reference]
    revised = planner.build_dataset(changed, max_pairs_per_instance=0)
    assert original.to_dict() == before
    assert revised.manifest['dataset_id'] != original.manifest['dataset_id']
    assert revised.manifest['hashes']['episodes-index'] != original.manifest['hashes']['episodes-index']
    assert revised.manifest['hashes']['instances-index'] == original.manifest['hashes']['instances-index']
    assert validate_dataset_manifest(revised.manifest) == revised.manifest


def test_model_registration_requires_full_saved_manifest(registry_fixture):
    planner, make_run = registry_fixture
    run = make_run()
    manifest = deepcopy(run.dataset_manifest)
    del manifest['created_at']
    reference = publish_json(planner, 'dataset-manifest', manifest)
    run.artifacts = [reference if item.role == 'dataset-manifest' else item for item in run.artifacts]
    before = planner.project.to_dict()
    with pytest.raises(Exception, match='DATASET_MANIFEST_INVALID'):
        planner.register_model(run)
    assert planner.project.to_dict() == before
