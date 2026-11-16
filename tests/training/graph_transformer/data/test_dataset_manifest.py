"""Training §43: готовые малые записи; без генератора задач, solver, L3/L4/train."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import EngineRegistry
from mission_planner.domain import (
    EngineProfile,
    EngineSpec,
    ExperimentIntent,
    Goals,
    ScenarioSnapshot,
    TeacherPlans,
)
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json, publish_records, read_json
from mission_planner.plugins.training.graph_transformer.data.episode_contract import canonical_fields
from mission_planner.plugins.training.graph_transformer.data.episodes import pack_masks
from mission_planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from mission_planner.plugins.training.graph_transformer.data.manifests import (
    finalize_manifest,
    selected_engine_profiles,
    source_metadata,
    validate_dataset_manifest,
)
from mission_planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    FEATURE_SCHEMA,
    NODE_FEATURES,
    STATE_FEATURES,
)
from mission_planner.storage.local_project_store import ProjectStore, digest
from training.graph_transformer.model.test_model_contract import registry_fixture


def engine_profiles(version='1.0'):
    return {kind: EngineSpec(name=kind, kind=kind, plugin_id='fixture-' + kind, plugin_version=version,
                implementation_digest=digest([kind, version]), scenarios=['laboratory']).to_dict()
            for kind in ('twin', 'observation', 'science')}


class FixtureTrainingDomain:
    """Произвольный прибор с буквально заданными признаками; не штатная физика."""

    VERSION = 'fixture-1'
    perturbation_generator_id = 'REFERENCE_SOLVER'

    def teacher(self, planner, intent, *, restart, physical_checks):
        from mission_planner.plugins.training.graph_transformer.environment.teachers import PreparedTeacher
        return PreparedTeacher(intent, planner.registry.resolve('scheduler', intent.scenario), 'REFERENCE_SOLVER',
                               {'restart': restart, 'physical_checks': physical_checks},
                               'physical' if physical_checks else 'structural_only')

    def check_plan(self, planner, schedule):
        from mission_planner.plugins.scheduler.checker import check_schedule
        return check_schedule(schedule)

    def input_bindings(self, intent):
        return []

    def build_graph(self, intent):
        ids = [goal.name for goal in intent.goals.get_items()]
        return {'schema': FEATURE_SCHEMA, 'scenario': intent.scenario.scenario, 'goal_ids': ids,
                'goal_groups': ['sample'] * len(ids), 'global_node': len(ids), 'horizon_s': intent.scenario.horizon_s,
                'domain_version': '1.0',
                'node_types': ['fixture'] * (len(ids) + 1), 'constraint_types': [],
                'node_features': [[0.]*len(NODE_FEATURES) for _ in range(len(ids) + 1)],
                'edges': [[0, 0]], 'edge_features': [[0.]*len(EDGE_FEATURES)]}

    def initial_features(self, scenario):
        return {'temperature_k': 12.}

    def measured_features(self, scenario, row):
        return {'temperature_k': row['temperature_k']} if 'temperature_k' in row else {}

    def hard_mask(self, intent, prefix, **kwargs):
        from mission_planner.domain import Action
        selected = {action.goal_id for action in prefix}
        start = max((action.get_end_s() for action in prefix), default=0.)
        actions = [None if goal.name in selected else Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id,
                    kind=goal.kind, start_s=start, duration_s=goal.duration_s) for goal in intent.goals.get_items()]
        return {'mask': [action is not None for action in actions] + [len(selected) == len(actions)],
                'actions': actions, 'reasons': [[] for _ in range(len(actions) + 1)], 'action_schema': 'goal-order-1.0'}


def fixture_registry(version='1.0'):
    from mission_planner.plugins.training.graph_transformer.workflow.operations import OPERATIONS
    from mission_planner.plugins.training.core.contracts import operation_contracts
    def metadata_only(*args, **kwargs):
        raise AssertionError('Этот fixture объявляет происхождение; вычислитель должен быть задан тестом явно')
    registry = EngineRegistry(plugins=(ApplicationPlugin(name='fixture', training_domains={'laboratory': FixtureTrainingDomain()},
        operations=tuple(zip(OPERATIONS, operation_contracts(provider_id='fixture'), strict=True))),))
    for kind in ('scheduler', 'twin', 'observation', 'science'):
        registry.register(NS(spec=EngineSpec(name=kind, kind=kind, plugin_id='fixture-' + kind, plugin_version=version,
            implementation_digest=digest([kind, version]), scenarios=['laboratory']),
            plan=metadata_only, check=metadata_only, repair=metadata_only, generate=metadata_only, infer=metadata_only))
    return registry


@pytest.fixture
def manifest_factory(tmp_path, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('manifests'), registry=fixture_registry(), artifact_store=store, run_directory=tmp_path / 'run')
    # Настоящий builder индексов получает уже заданные episodes; физические
    # признаки и outcomes не вычисляются в этой проверке.
    monkeypatch.setattr(episodes, 'episode_record', lambda context, row: read_json(context, row['reference']))
    def make(prefix='base', splits=('train', 'test'), version='1.0', unused=True, validation_attempts=1):
        planner.registry.engines = fixture_registry(version).engines
        instances, plans = [], []
        for index, split in enumerate((*splits, 'ood_test') if unused else splits):
            identity = prefix + str(index)
            scene = ScenarioSnapshot(name=identity, scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z',
                horizon_s=10., time_quantum_s=1., config={'fixture_id': identity},
                profile=EngineProfile(name='fixture', **{kind: 'fixture-' + kind for kind in ('scheduler', 'twin', 'observation', 'science')}))
            intent = ExperimentIntent(name=identity, scenario=scene, goals=Goals(name='empty'))
            graph = {'schema': FEATURE_SCHEMA, 'scenario': 'laboratory', 'node_types': ['fixture'], 'constraint_types': [], 'goal_ids': [],
                'node_features': [[float(index)]*len(NODE_FEATURES)], 'edge_features': [[float(index)]*len(EDGE_FEATURES)]}
            instance = build_instance(planner, intent, instance_id=identity, family_id=identity, split=split)
            instance['graph']['node_features'] = graph['node_features']
            instance['graph']['edge_features'] = graph['edge_features']
            ref = publish_json(planner, 'training-instance', instance)
            instances.append({'instance_id': identity, 'family_id': identity, 'split': split, 'reference': ref.to_dict()})
            if index >= len(splits):
                continue  # источник без teacher plans остаётся в instance_count
            for attempt in range(2 if split == 'train' else validation_attempts if split == 'validation' else 1):
                episode_id = identity + '-' + str(attempt)
                measured = split != 'train'
                episode = {'schema_version': 'planner-training-episode-1.0', 'episode_id': episode_id,
                    'instance_id': identity, 'instance_ref': ref.to_dict(), 'plan_ref': ref.to_dict(),
                    'evaluation_ref': ref.to_dict() if measured else None,
                    'family_id': identity, 'split': split, 'generator': {'engine_id': 'fixture', 'seed': 10 + attempt},
                    'teacher_actions': [0], 'action_goal_ids': [], 'policy_eligible': [True], 'valid_action_masks': pack_masks([[True]]),
                    'structural_feasible': True, 'state_trace_summary': [[float(index), 1.]*len(STATE_FEATURES)],
                    'simulation_success': False if measured else None,
                    'simulation_summary': {'status': 'simulation_failure', 'full_native_calls': 0} if measured else None,
                    'metrics': {'duration_s': float(index + 1)}, 'objective_directions': {}, 'objective_definitions': {},
                    'violations': [], 'provenance': {'label_scope': 'structural_only'}}
                canonical_fields(episode, {'generator': {'plugin_version': version}, 'generator_parameters': {},
                    'actions': [{'name': 'service', 'goal_id': 'service', 'start_s': 0., 'duration_s': float(index + 1)}]},
                    {'simulation_success': False, 'physical_outcome': {}} if measured else None)
                epref = publish_json(planner, 'fixture-episode', episode)
                plans.append({'plan_id': episode_id, 'instance_id': identity, 'family_id': identity, 'split': split, 'reference': epref.to_dict(),
                              'evaluation_ref': epref.to_dict() if measured else None})
        instance_ref, _ = publish_records(planner, 'instances-index', instances)
        plan_ref, _ = publish_records(planner, 'plans-index', plans)
        teacher = TeacherPlans(name=prefix, instances_ref=instance_ref, artifacts=[plan_ref], configuration={'fixture': True})
        return planner.build_dataset(teacher, max_pairs_per_instance=0), teacher
    return planner, make


def test_complete_manifest_counts_all_inputs_and_uses_saved_engine_versions(manifest_factory):
    planner, make = manifest_factory
    dataset, teachers = make()
    manifest = validate_dataset_manifest(dataset.manifest)
    assert manifest['instance_count'] == 3 and manifest['episode_count'] == 3
    assert manifest['expensive_rollout_count'] == 1 and manifest['statistics']['full_native_calls'] == 0
    assert manifest['splits'] == {'train': 2, 'test': 1}
    assert manifest['statistics']['normalization']['node']['count'] == 1
    assert manifest['statistics']['normalization']['node']['mean'] == [0.]*len(NODE_FEATURES)
    assert manifest['domain_versions']['scenario_schema'] == ['1.0']
    assert manifest['domain_versions']['graph_schema'] == [FEATURE_SCHEMA]
    assert set(manifest['domain_versions']) == {'scenario_schema', 'graph_schema', 'constraint_model', 'resource_model'}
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
    records = engine_profiles()
    calls = []
    def resolve(kind, scene):
        calls.append((kind, scene))
        return NS(spec=EngineSpec.from_dict(records[kind]))
    scene = NS(profile=NS(twin='fixture-twin', observation='fixture-observation', science='fixture-science'))
    assert selected_engine_profiles(NS(registry=NS(resolve=resolve)), scene) == records
    assert calls == [(kind, scene) for kind in ('twin', 'observation', 'science')]
    calls.clear()
    scene.profile.observation = scene.profile.science = ''
    assert selected_engine_profiles(NS(registry=NS(resolve=resolve)), scene) == {'twin': records['twin']}
    assert calls == [('twin', scene)]


@pytest.mark.parametrize('missing', ['created_at', 'domain_versions', 'simulators', 'l4_generators', 'statistics',
                                    'sources', 'hashes', 'splits', 'random_seeds', 'sampling_policy'])
def test_required_manifest_fields_cannot_disappear(manifest_factory, missing):
    _, make = manifest_factory
    dataset, _ = make()
    manifest = deepcopy(dataset.manifest); del manifest[missing]
    with pytest.raises(PlannerError, match='DATASET_MANIFEST_INVALID'):
        validate_dataset_manifest(manifest)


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


@pytest.mark.parametrize('damage', ['missing', 'profile'])
def test_missing_source_metadata_is_not_replaced_with_current_installation(manifest_factory, damage):
    planner, make = manifest_factory
    _, teachers = make()
    from mission_planner.plugins.training.core.storage import iter_records
    row = next(iter(iter_records(planner, teachers.instances_ref)))
    instance = read_json(planner, row['reference'])
    if damage == 'missing': del instance['engine_profiles']
    else: instance['engine_profiles']['twin']['plugin_id'] = 'another'
    ref = publish_json(planner, 'training-instance', instance)
    index, _ = publish_records(planner, 'instances-index', [{**row, 'reference': ref.to_dict()}])
    with pytest.raises(PlannerError, match='DATASET_SOURCE_METADATA_(MISSING|INVALID)'):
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
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, make = manifest_factory
    dataset, _ = make()
    del dataset.manifest['created_at']
    def forbidden(*args, **kwargs):
        pytest.fail('Model allocation must not be reached')
    monkeypatch.setattr(learning, 'PlannerNetwork', forbidden)
    with pytest.raises(PlannerError, match='DATASET_MANIFEST_INVALID'):
        learning.train_model(planner, dataset, {})


def test_declared_index_hash_must_match_dataset_references(manifest_factory):
    from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_artifacts
    planner, make = manifest_factory
    dataset, _ = make()
    validate_dataset_artifacts(dataset)
    changed = deepcopy(dataset.manifest)
    changed['hashes']['instances-index'] = '0'*64
    dataset.manifest = finalize_manifest(planner, changed)
    with pytest.raises(PlannerError, match='DATASET_ARTIFACT_MISMATCH'):
        validate_dataset_artifacts(dataset)


def test_changed_episode_changes_manifest_identity_and_keeps_original(manifest_factory):
    from mission_planner.plugins.training.core.storage import iter_records
    planner, make = manifest_factory
    original, teacher = make()
    before = deepcopy(original.to_dict())
    rows = list(iter_records(planner, by_role(teacher, 'plans-index')))
    episode = read_json(planner, rows[0]['reference'])
    episode['metrics']['duration_s'] += .25
    episode['plan'][0]['duration_s'] += .25
    episode['objective_vector_fast']['duration_s'] += .25
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import label_groups
    episode.update(label_groups(episode))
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
