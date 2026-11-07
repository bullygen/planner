"""Training §47: квоты на буквальных индексах, без генерации или симуляции."""

from copy import deepcopy

import pytest

from mission_planner.domain import TeacherPlans
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from mission_planner.plugins.training.graph_transformer.data import episodes
from mission_planner.plugins.training.graph_transformer.data.production import select_simulation_batch
from mission_planner.plugins.training.graph_transformer.data.sampling import validate_mix
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.workflow.test_training_workflow_contract import workflow


def make_sources(planner, instances):
    """Два interleaved instances, три источника, по три буквальных плана."""
    def records():
        for attempt in range(3):
            for source in ('GDS', 'GDS_PERTURBED', 'NEURAL_POLICY'):
                for instance in ('a', 'b'):
                    identity = f'{instance}-{source}-{attempt}'
                    ref = publish_json(planner, 'teacher-plan', {'generator_id': source, 'plan_id': identity})
                    yield {'plan_id': identity, 'instance_id': instance, 'split': 'train' if instance == 'a' else 'test',
                           'family_id': instance, 'reference': ref.to_dict()}
    ref, _ = publish_records(planner, 'plans-index', records())
    return TeacherPlans(name='sources', instances_ref=instances, artifacts=[ref])


def test_source_quotas_select_before_outcomes_keep_original_records_and_replay(manifest_factory):
    planner, make = manifest_factory
    _, base = make()
    source = make_sources(planner, base.instances_ref)
    before = deepcopy(source.to_dict())
    mix = {'GDS': {'dataset': 2, 'simulation': 1}, 'NEURAL_POLICY': {'dataset': 1, 'simulation': 1}}
    result = planner.select_simulation_batch(source, max_rollouts=3, per_instance=2, sampling_mix=mix)
    rows = list(iter_records(planner, by_role(result, 'plans-index')))
    assert len(rows) == 18
    assert [row['plan_id'] for row in rows if row['include_in_dataset']] == [
        'a-GDS-0', 'b-GDS-0', 'a-NEURAL_POLICY-0', 'b-NEURAL_POLICY-0', 'a-GDS-1', 'b-GDS-1']
    assert [row['plan_id'] for row in rows if row['simulate']] == ['a-GDS-0', 'b-GDS-0', 'a-NEURAL_POLICY-0']
    assert result.provenance['sampling_counts'] == {
        'GDS': {'available': 6, 'dataset': 4, 'simulation': 2},
        'GDS_PERTURBED': {'available': 6, 'dataset': 0, 'simulation': 0},
        'NEURAL_POLICY': {'available': 6, 'dataset': 2, 'simulation': 1}}
    again = planner.select_simulation_batch(source, max_rollouts=3, per_instance=2, sampling_mix=mix)
    assert again.to_dict() == result.to_dict() and source.to_dict() == before
    assert not list(planner.run_directory.glob('sampling-*'))
    planner.artifact_store.save(planner.project.name, planner.project)
    reopened = planner.artifact_store.open(planner.project.name)
    assert reopened.get_item(result.name).configuration['sampling_mix'] == mix


def test_no_mix_preserves_dataset_and_applies_global_and_per_source_budget(manifest_factory):
    planner, make = manifest_factory
    _, base = make()
    source = make_sources(planner, base.instances_ref)
    result = select_simulation_batch(planner, source, max_rollouts=10, per_instance=1)
    rows = list(iter_records(planner, by_role(result, 'plans-index')))
    assert all(row['include_in_dataset'] for row in rows)
    assert sum(row['simulate'] for row in rows) == 6
    zero = select_simulation_batch(planner, source, max_rollouts=0, per_instance=5)
    assert not any(row['simulate'] for row in iter_records(planner, by_role(zero, 'plans-index')))


def test_dataset_filter_excludes_prefixes_and_normalization_but_keeps_failure(manifest_factory):
    planner, make = manifest_factory
    _, source = make(unused=False)
    rows = list(iter_records(planner, by_role(source, 'plans-index')))
    # Один train episode исключён до симуляции; test episode содержит failure.
    rows[0]['include_in_dataset'] = False
    rows[1]['include_in_dataset'] = rows[2]['include_in_dataset'] = True
    index, _ = publish_records(planner, 'plans-index', rows)
    source.artifacts = [index]
    result = planner.build_dataset(source, max_pairs_per_instance=2)
    saved = [read_json(planner, row['reference']) for row in iter_records(planner, by_role(result, 'episodes-index'))]
    assert len(saved) == 2 and saved[-1]['simulation_success'] is False
    assert result.manifest['episode_count'] == result.manifest['prefix_count'] == 2
    assert result.manifest['splits'] == {'train': 1, 'test': 1}
    assert result.manifest['normalization']['state']['count'] == 1
    assert result.manifest['ranking_pair_count'] == 0


@pytest.mark.parametrize('mix', [{}, [], {'UNKNOWN': {'dataset': 1, 'simulation': 1}},
    {'GDS': {'dataset': 1}}, {'GDS': {'dataset': 1, 'simulation': 2}},
    {'GDS': {'dataset': True, 'simulation': 0}}, {'GDS': {'dataset': 1.5, 'simulation': 0}},
    {'GDS': {'dataset': -1, 'simulation': 0}}, {'GDS': {'dataset': 1, 'simulation': 0, 'weight': 1}}])
def test_invalid_mix_fails_before_first_pipeline_stage(workflow, mix):
    planner, source, calls = workflow
    source.config['selection']['sampling_mix'] = mix
    with pytest.raises(Exception, match='TRAINING_SAMPLING_INVALID'):
        planner.dataset(source)
    assert calls == []


def test_sqlite_counters_cleaned_on_corrupt_record(manifest_factory):
    planner, make = manifest_factory
    _, base = make()
    source = make_sources(planner, base.instances_ref)
    # Повреждённая запись после первой не должна оставить временный каталог.
    rows = list(iter_records(planner, by_role(source, 'plans-index')))
    rows[1]['reference']['sha256'] = '0' * 64
    ref, _ = publish_records(planner, 'plans-index', rows)
    source.artifacts = [ref]
    with pytest.raises(PlannerError):
        select_simulation_batch(planner, source, max_rollouts=2, per_instance=1)
    assert not list(planner.run_directory.glob('sampling-*'))
