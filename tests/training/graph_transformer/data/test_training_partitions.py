"""Training §23: только заданные записи и индексы; нет генерации/solver/train."""

from copy import deepcopy

import pytest

from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ScenarioSnapshot,
    TeacherPlans,
    TrainingInstances,
)
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from mission_planner.plugins.training.graph_transformer.data.partitions import (
    partition_index,
    require_episode_split,
    require_training_splits,
    training_rows,
)
from mission_planner.plugins.training.graph_transformer.data.production import physical_identity
from training.graph_transformer.data.test_dataset_manifest import manifest_factory


def input_record(planner, identity, family, split, *, physical='fixture'):
    scene = ScenarioSnapshot(name=identity, scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z', horizon_s=10.,
        time_quantum_s=1., profile=EngineProfile(name='profile'), config={'laboratory_setting': physical})
    intent = ExperimentIntent(name=identity, scenario=scene, goals=Goals(name='goals'))
    item = {'instance_id': identity, 'instance_family_id': family, 'split': split, 'intent': intent.to_dict()}
    ref = publish_json(planner, 'training-instance', item)
    row = {'instance_id': identity, 'family_id': family, 'split': split, 'reference': ref.to_dict()}
    return row, item


@pytest.mark.parametrize('split', ['validation', 'test', 'ood_test'])
@pytest.mark.parametrize('same', ['family', 'physical'])
def test_family_or_physical_input_cannot_cross_any_holdout(manifest_factory, split, same):
    planner, _ = manifest_factory
    first = input_record(planner, 'one', 'family', 'train')
    second = input_record(planner, 'two', 'family' if same == 'family' else 'other', split,
                          physical='another' if same == 'family' else 'fixture')
    with pytest.raises(PlannerError, match='TRAINING_SPLIT_LEAKAGE'):
        with partition_index(planner) as index:
            assert index.connection.execute('PRAGMA cache_size').fetchone()[0] == -2048
            assert index.connection.execute('PRAGMA temp_store').fetchone()[0] == 1
            index.add(*first)
            index.add(*second)
    assert not list(planner.run_directory.glob('training-partitions-*.sqlite*'))


@pytest.mark.parametrize('field,value', [('instance_id', 'other'), ('family_id', 'other'), ('split', 'test'),
                                       ('split', 'unknown'), ('family_id', ''), ('instance_id', '')])
def test_index_cannot_disagree_with_immutable_input(manifest_factory, field, value):
    planner, _ = manifest_factory
    row, item = input_record(planner, 'one', 'family', 'train')
    row[field] = value
    with partition_index(planner) as index:
        with pytest.raises(PlannerError, match='TRAINING_SPLIT_INVALID'):
            index.add(row, item)


def test_duplicate_instance_does_not_double_count_training_normalization(manifest_factory):
    planner, _ = manifest_factory
    row, item = input_record(planner, 'one', 'family', 'train')
    with partition_index(planner) as index:
        index.add(row, item)
        with pytest.raises(PlannerError, match='TRAINING_INSTANCE_DUPLICATE'):
            index.add(row, item)


def test_solver_seeds_names_and_decisions_do_not_hide_same_physical_input(manifest_factory):
    planner, _ = manifest_factory
    row, item = input_record(planner, 'one', 'family', 'test')
    source = ExperimentIntent.from_dict(item['intent'])
    altered = source.clone()
    altered.name = altered.scenario.name = altered.goals.name = 'renamed'
    altered.seed = altered.scenario.seed = 999
    altered.scenario.profile.name = 'another-profile'
    altered.scenario.profile.scheduler = 'learned'
    altered.scenario.profile.outer = 'another-search'
    altered.scenario.config['gds'] = {'iterations': 1, 'restarts': 9}
    altered.scenario.config['learned_scheduler'] = {'model_id': 'other'}
    altered.decisions = {'preferred_starts_s': {'not-a-real-goal': 1.}}
    assert physical_identity(source) == physical_identity(altered)
    modified = {**item, 'instance_id': 'two', 'instance_family_id': 'renamed-family', 'split': 'train', 'intent': altered.to_dict()}
    ref = publish_json(planner, 'training-instance', modified)
    other = {'instance_id': 'two', 'family_id': 'renamed-family', 'split': 'train', 'reference': ref.to_dict()}
    with partition_index(planner) as index:
        index.add(row, item)
        with pytest.raises(PlannerError, match='TRAINING_SPLIT_LEAKAGE'):
            index.add(other, modified)
    altered.scenario.config['laboratory_setting'] = 'different'
    assert physical_identity(source) != physical_identity(altered)


@pytest.mark.parametrize('change', ['row_split', 'row_family', 'episode_split', 'episode_family', 'instance', 'reference', 'episode_id'])
def test_builder_rejects_episode_rerouted_from_its_source(manifest_factory, monkeypatch, change):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    planner, make = manifest_factory
    _, teachers = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    rows = list(iter_records(planner, by_role(teachers, 'plans-index')))
    if change in ('row_split', 'row_family'):
        rows[0]['split' if change == 'row_split' else 'family_id'] = 'test'
    else:
        item = read_json(planner, rows[0]['reference'])
        if change == 'episode_split': item['split'] = 'test'
        elif change == 'episode_family': item['family_id'] = 'other'
        elif change == 'instance': item['instance_id'] = 'absent'
        elif change == 'reference': item['instance_ref']['sha256'] = '0'*64
        else: item['episode_id'] = 'changed'
        rows[0]['reference'] = publish_json(planner, 'fixture-episode', item).to_dict()
    ref, _ = publish_records(planner, 'plans-index', rows)
    altered = teachers.clone(); altered.artifacts = [ref]
    before = planner.project.to_dict()
    with pytest.raises(Exception, match='TRAINING_SPLIT_LEAKAGE'):
        planner.build_dataset(altered, max_pairs_per_instance=0)
    assert planner.project.to_dict() == before
    assert not list(planner.run_directory.glob('episode-index-*.sqlite*'))


def test_prefixes_and_ranking_inherit_episode_split_and_holdouts_do_not_change_normalization(manifest_factory, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    planner, make = manifest_factory
    def ready_episode(context, row):
        item = read_json(context, row['reference'])
        item['teacher_actions'] = [0, 1, 2]
        item['state_trace_summary'] *= 3
        item['action_goal_ids'] = ['one', 'two']
        item['valid_action_masks'] = episodes.pack_masks([[True, True, False], [False, True, False], [False, False, True]])
        item['policy_eligible'] = [True] * 3
        item['plan'] += [{'name': 'one', 'goal_id': 'one', 'start_s': 0., 'duration_s': .25},
                         {'name': 'two', 'goal_id': 'two', 'start_s': .25, 'duration_s': .25}]
        item['metrics']['objective:fixture'] = float(item['episode_id'].endswith('-1'))
        item['objective_definitions'] = {'objective:fixture': {'unit': '1', 'direction': 'max', 'source': 'planning', 'metric': 'fixture'}}
        item['objective_directions'] = {'objective:fixture': 'max'}
        from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
            episode_sources,
            label_groups,
        )
        item['label_sources'] = episode_sources(item)
        item.update(label_groups(item))
        return item
    monkeypatch.setattr(episodes, 'episode_record', ready_episode)
    original, teachers = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    result = planner.build_dataset(teachers, max_pairs_per_instance=2)
    manifest = result.manifest
    require_training_splits(manifest)
    assert manifest['normalization']['node']['mean'] == [0.] * len(manifest['normalization']['node']['mean'])
    assert manifest['target_normalization']['duration_s']['mean'] == [1.]
    assert manifest['normalization']['node']['count'] == 1
    eps = {row['episode_id']: row for row in iter_records(planner, by_role(result, 'episodes-index'))}
    prefixes = list(iter_records(planner, by_role(result, 'prefix-index')))
    assert len(prefixes) == 3 * len(eps)
    for identity, episode in eps.items():
        chosen = [row for row in prefixes if row['episode_id'] == identity]
        assert [row['step_index'] for row in chosen] == [0, 1, 2]
        assert {row['split'] for row in chosen} == {episode['split']}
    pairs = list(iter_records(planner, by_role(result, 'ranking-index')))
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair['split'] == eps[pair['better_id']]['split'] == eps[pair['worse_id']]['split'] == 'train'
    assert result.manifest['normalization'] == original.manifest['normalization']


def test_aggregation_checks_holdouts_before_any_model_collection(manifest_factory):
    from mission_planner.plugins.training.graph_transformer.workflow.aggregation import (
        validate_aggregation_inputs,
    )
    planner, make = manifest_factory
    base, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    rows = list(iter_records(planner, by_role(base, 'instances-index')))
    source = next(row for row in rows if row['split'] == 'ood_test')
    item = read_json(planner, source['reference'])
    item.update(instance_id='renamed', instance_family_id='fresh-family', split='train')
    item['intent']['seed'] = 999
    reference = publish_json(planner, 'training-instance', item)
    index, _ = publish_records(planner, 'instances-index', [{'instance_id': 'renamed', 'family_id': 'fresh-family',
        'split': 'train', 'reference': reference.to_dict()}])
    with pytest.raises(PlannerError, match='TRAINING_SPLIT_LEAKAGE'):
        validate_aggregation_inputs(planner, base, TrainingInstances(name='proposal', artifacts=[index]))


def test_training_row_selection_keeps_only_refs_and_never_opens_holdout_bodies(manifest_factory, monkeypatch):
    planner, make = manifest_factory
    dataset, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    def forbidden(*args, **kwargs):
        pytest.fail('Row selection must not load any episode body into shuffle buffer')
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', forbidden)
    assert len(list(training_rows(planner, dataset, 'train'))) == 2
    assert len(list(training_rows(planner, dataset, 'validation'))) == 1
    for split in ('test', 'ood_test'):
        with pytest.raises(PlannerError, match='TRAINING_HOLDOUT_FORBIDDEN'):
            list(training_rows(planner, dataset, split))


@pytest.mark.parametrize('missing', ['train', 'validation', 'test', 'ood_test'])
def test_every_holdout_is_required_before_training(manifest_factory, missing):
    planner, make = manifest_factory
    from mission_planner.plugins.training.graph_transformer.data.manifests import finalize_manifest
    from mission_planner.plugins.training.graph_transformer.learning.trainer import train_model
    dataset, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    manifest = deepcopy(dataset.manifest)
    # Перенос счётчика сохраняет формальный manifest; trainer обязан потребовать
    # отсутствующий split раньше конфигурации модели/выделения весов.
    target = 'validation' if missing == 'train' else 'train'
    manifest['splits'][target] += manifest['splits'].pop(missing)
    manifest['measured_by_split'] = {}  # Для этого fixture не утверждаем L3 labels.
    manifest['expensive_rollout_count'] = 0
    manifest['head_label_sources'].pop('p_simulation_success', None)
    for entry in manifest['head_label_sources'].values():
        entry['counts'].pop(missing, None)
    if missing == 'train':
        manifest['target_normalization'] = {}
    if missing == 'validation':
        from mission_planner.plugins.training.graph_transformer.inference.graph_size_ood import empty_ranges
        manifest['validation_graph_size'] = empty_ranges()
    dataset.manifest = finalize_manifest(planner, manifest)
    reference = publish_json(planner, 'dataset-manifest', dataset.manifest)
    dataset.artifacts = [reference if ref.role == 'dataset-manifest' else ref for ref in dataset.artifacts]
    with pytest.raises(PlannerError, match='TRAINING_SPLIT_EMPTY'):
        train_model(planner, dataset, {})


def test_wrong_ranking_episode_is_rejected_before_network_execution(manifest_factory, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, make = manifest_factory
    dataset, _ = make(splits=('train', 'test'), unused=False)
    rows = list(iter_records(planner, by_role(dataset, 'episodes-index')))
    train, held = rows[0], next(row for row in rows if row['split'] == 'test')
    def forbidden(*args, **kwargs):
        pytest.fail('Network must not see a holdout episode during ranking loss')
    monkeypatch.setattr(learning, 'episode_forward', forbidden)
    pair = {'split': 'train', 'instance_id': train['instance_id'], 'better_id': train['episode_id'],
            'worse_id': held['episode_id'], 'better_ref': train['reference'], 'worse_ref': held['reference']}
    with pytest.raises(PlannerError, match='TRAINING_SPLIT_LEAKAGE'):
        learning.pair_loss(planner, None, dataset.manifest, pair, {}, 'cpu')
