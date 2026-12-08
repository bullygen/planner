"""Training §8: MSB dataset, aggregation на готовых данных, без обучения/физики."""

from types import SimpleNamespace as NS

import pytest

from planner.domain import ModelRegistryEntry, ScenarioGeneratorConfig
from planner.plugins.training.core.storage import by_role, iter_records, read_json
from planner.plugins.training.graph_transformer.data import episodes
from planner.plugins.training.graph_transformer.data.episodes import episode_record
from planner.plugins.training.graph_transformer.data.instance_contract import (
    read_instance,
    restore_intent,
)
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.planner.training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation


def index(planner, dataset, role):
    return list(iter_records(planner, by_role(dataset, role)))


@pytest.mark.parametrize('outcome', ['success', 'partial_failure', 'science_failure'])
def test_public_dataset_and_aggregation_preserve_holdout_and_physical_outcomes(ready_evaluation, monkeypatch, outcome):
    data = ready_evaluation
    planner = data.planner
    # Остальные fixtures используют подставные episodes. Здесь нужен настоящий
    # builder: подменяются только teacher/model и приборы, выдающие готовые числа.
    monkeypatch.setattr(episodes, 'episode_record', episode_record)
    saved = next(iter_records(planner, data.selected.instances_ref))
    intent = restore_intent(read_instance(planner, saved['reference']))

    def family(name, split):
        template = intent.to_dict()
        template['scenario']['config']['fixture_identity'] = name
        return {'family_id': name, 'split': split, 'seed': 11, 'instances': 1, 'intent': template}

    config = {'generation': {'max_instances': 4, 'families': [family(split, split) for split in
                  ('train', 'validation', 'test', 'ood_test')]},
              'teacher': {'restarts': 2, 'physical_checks': False},
              'perturbations': {'per_plan': 0, 'seed': 1, 'move_slots': 1},
              'selection': {'max_rollouts': 0, 'per_instance': 0},
              'simulation': {'workers': 1}, 'science': {'workers': 1},
              'dataset': {'max_pairs_per_instance': 2}}
    source = ScenarioGeneratorConfig(name='literal-templates', config=config)
    before_source = source.to_dict()
    base = planner.dataset(source)
    before_base = base.to_dict()
    assert base.manifest['instance_count'] == 4 and base.manifest['episode_count'] == 8
    assert base.manifest['prefix_count'] == 24 and base.manifest['expensive_rollout_count'] == 0
    assert not data.calls  # Все восемь базовых plans остаются дешёвыми.
    original = {role: index(planner, base, role) for role in
                ('instances-index', 'episodes-index', 'prefix-index', 'ranking-index')}
    fresh = planner.generate_training_instances(ScenarioGeneratorConfig(name='new-literal-template', config={
        'generation': {'max_instances': 1, 'families': [family('new-train', 'train')]}}))
    model = ModelRegistryEntry(name='literal-model', contract={
        'weights_sha256': 'a'*64, 'parameter_count': 1, 'regression_heads': [],
        'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking']})
    planner.project.add_item(model)
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: NS(
        contract=model.contract, ood=lambda *args, **kwargs: {'detected': False}))
    monkeypatch.setattr(inference, 'value_prediction', lambda *args, **kwargs: {'metrics': {}})

    def proposal(context, bundle, instance, graph, options):
        plan = context.registry.get('scheduler', 'fixture-scheduler').plan(instance)
        plan.actions[1].start_s += 1.
        plan.actions[1].parameters['instrument_setting'] = .25
        return [{'actions': plan.actions}], {}

    monkeypatch.setattr(inference, 'decode_proposals', proposal)
    data.success = outcome != 'partial_failure'
    data.fail = 'science' if outcome == 'science_failure' else None
    journal_start = len(planner.journal.entries)
    merged = planner.dataset_aggregation(base, instances=fresh.name, models=[model.name], configuration={
        'max_ensemble_parameters': 1, 'max_instances': 1, 'max_proposals_per_model': 1,
        'max_rollouts': 1, 'selection_priority': ['disagreement'], 'search': {}, 'seed': 7},
        simulation={'workers': 1}, science={'workers': 1}, dataset={'max_pairs_per_instance': 2})
    assert source.to_dict() == before_source and base.to_dict() == before_base
    assert merged.manifest['instance_count'] == 5 and merged.manifest['episode_count'] == 10
    assert merged.manifest['splits'] == {'train': 4, 'validation': 2, 'test': 2, 'ood_test': 2}
    assert merged.manifest['expensive_rollout_count'] == 1 and merged.manifest['full_native_calls'] == 0
    assert merged.manifest['parent_datasets'][0] == base.manifest['dataset_id']
    for role, records in original.items():
        assert index(planner, merged, role)[:len(records)] == records
        assert index(planner, base, role) == records
    new_rows = index(planner, merged, 'episodes-index')[8:]
    teacher, neural = [read_json(planner, row['reference']) for row in new_rows]
    assert teacher['simulation_success'] is None and teacher['evaluation_ref'] is None
    assert neural['generator']['engine_id'] == 'NEURAL_POLICY'
    assert neural['simulation_success'] is (outcome != 'partial_failure')
    labels = read_json(planner, neural['evaluation_ref'])
    if outcome == 'science_failure':
        assert labels['science'] is None
    else:
        assert labels['science']['metrics'] == {'count': 1 if outcome == 'partial_failure' else 2}
    assert [call[0] for call in data.calls] == ['twin', 'observation', 'science']
    operations = [entry['operation'] for entry in planner.journal.entries[journal_start:]]
    assert operations == ['collect_model_plans', 'simulate_training', 'run_science_generator',
                          'build_dataset', 'merge_datasets', 'dataset_aggregation']
    # Каждый prefix ссылается на сохранённую episode; полные наблюдения не копируются.
    prefixes = index(planner, merged, 'prefix-index')
    assert len(prefixes) == merged.manifest['prefix_count'] == 30
    assert {row['split'] for row in prefixes[-6:]} == {'train'}
    assert len(index(planner, merged, 'ranking-index')) == merged.manifest['ranking_pair_count']

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
