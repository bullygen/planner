"""Training §30: сохранённые два исхода 13 K; никаких научных/native вычислений."""

import sqlite3
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.domain import TeacherPlans, TrainingInstances
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from mission_planner.plugins.training.graph_transformer.data import episodes
from mission_planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
from mission_planner.plugins.training.graph_transformer.data.episodes import episode_record as real_episode
from mission_planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
from mission_planner.plugins.training.graph_transformer.inference import engine as inference
from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
    episode_sources,
    label_groups,
)
from mission_planner.plugins.training.graph_transformer.workflow import active_evidence, aggregation
from training.graph_transformer.data.test_dataset_manifest import fixture_registry, manifest_factory
from training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation
from training.graph_transformer.data.test_training_instance_contract import input_factory
from training.graph_transformer.workflow.test_training_active_learning import model_entries, selection


@pytest.fixture
def history(ready_evaluation, monkeypatch):
    data = ready_evaluation
    planner = data.planner
    measured = planner.simulate_training(data.selected, workers=1)  # Two literal ReadyTwin results.
    episode_rows, originals = [], []
    for row in iter_records(planner, by_role(measured, 'plans-index')):
        episode = real_episode(planner, row)
        episode['metrics']['objective:time'] = 2.
        episode['objective_definitions']['objective:time'] = {'source': 'planning', 'metric': 'duration_s',
            'direction': 'min', 'unit': 's', 'reduction': None, 'bound': None}
        episode['objective_directions']['objective:time'] = 'min'
        episode['label_sources'] = episode_sources(episode)
        episode.update(label_groups(episode))
        plan = read_json(planner, episode['plan_ref'])
        plan['active_learning'] = {'models': ['a'*64, 'b'*64],
            'prediction_sources': deepcopy(episode['label_sources']),
            'ensemble_predictions': [{'metrics': {'resource:temperature_k': 9., 'objective:time': 1.}},
                                     {'metrics': {'resource:temperature_k': 13., 'objective:time': 3.}}]}
        episode['plan_ref'] = publish_json(planner, 'on-policy-plan', plan).to_dict()
        validate_episode(episode)
        originals.append(episode)
        episode_rows.append({**row, 'reference': publish_json(planner, 'fixture-episode', episode).to_dict()})
    index, _ = publish_records(planner, 'plans-index', episode_rows)
    teachers = TeacherPlans(name='history-input', instances_ref=measured.instances_ref, artifacts=[index])
    # Builder consumes literal episodes, as in manifest_factory; labels are not computed here.
    dataset = planner.build_dataset(teachers, max_pairs_per_instance=0)
    config = selection(selection_priority=['pareto_improvement', 'physical_boundary', 'prediction_error'],
        evidence={'datasets': [dataset.name], 'max_episodes': 2, 'max_instances': 1},
        physical_boundary={'resource:temperature_k': {'side': 'upper', 'bound': 13., 'distance': 0., 'unit': 'K'}},
        pareto_improvement={'objectives': ['objective:time'], 'scales': {'objective:time': 1.},
            'units': {'objective:time': 's'}, 'reference_point': {'objective:time': 4.},
            'minimum_improvement': 0., 'max_archive_points': 1},
        prediction_error={'scope': 'instance', 'thresholds': {'resource:temperature_k': {'absolute': 3., 'unit': 'K'}}})
    instance = read_json(planner, originals[0]['instance_ref'])
    return NS(planner=planner, data=data, dataset=dataset, teachers=teachers, originals=originals, config=config,
        sources=originals[0]['label_sources'], intent=restore_intent(instance), instance=instance)


def evidence(history, config=None):
    database = sqlite3.connect(':memory:')  # Only two records; production uses a temporary disk database.
    return active_evidence.ActiveEvidence(history.planner, database, config or history.config, history.sources), database


def test_exact_archive_history_and_explicit_scope(history):
    item, database = evidence(history)
    try:
        front, errors = item.instance(history.intent, 'family')
        assert len(front.front) == 1 and front.base == 2.  # Duplicate outcome is one geometric point.
        assert errors['selected'] and errors['available']
        head = errors['heads']['resource:temperature_k']
        assert head['comparisons'] == 4 and head['comparisons_over_threshold'] == 2
        assert head['maximum_absolute_error'] == 4. and head['example_model'] == 'a'*64
        assert head['example_episode_ref']['sha256']
        changed = history.intent.clone()
        changed.scenario.config['initial_temperature_k'] = 14.
        front, errors = item.instance(changed, 'family')
        assert front.base is None and not errors['available'] and not errors['selected']
        item.config['prediction_error']['scope'] = 'family'
        assert item.instance(changed, 'family')[1]['selected']
    finally:
        database.close()


def test_error_unit_conversion_and_strict_threshold(history):
    config = deepcopy(history.config)
    config['prediction_error']['thresholds']['resource:temperature_k'] = {'absolute': 4000., 'unit': 'mK'}
    item, database = evidence(history, config)
    try:
        errors = item.instance(history.intent, 'family')[1]
        assert not errors['selected'] and errors['available']
        assert errors['heads']['resource:temperature_k']['maximum_absolute_error'] == 4000.
    finally: database.close()


def test_collector_records_all_criteria_no_l3_and_reproducible_identity(history, monkeypatch):
    entries = model_entries()
    for entry in entries:
        entry.contract.update(regression_heads=['objective:time', 'resource:temperature_k'], head_label_sources={
            head: {'trained': True, 'label_source': history.sources[head], 'train_label_count': 2}
            for head in ('objective:time', 'resource:temperature_k')})
    monkeypatch.setattr(inference, 'ModelBundle', lambda planner, entry: NS(contract=entry.contract,
        index=entries.index(entry), ood=lambda *args, **kw: {'detected': False}))
    monkeypatch.setattr(inference, 'decode_proposals', lambda *args, **kw: ([], {}))
    monkeypatch.setattr(inference, 'value_prediction', lambda bundle, *args, **kw: {'metrics': {
        'objective:time': (1., 3.)[bundle.index], 'resource:temperature_k': 13.}})
    source = TrainingInstances(name='next', artifacts=[history.teachers.instances_ref])
    before = deepcopy(history.data.calls)
    from mission_planner.plugins.training.graph_transformer.model import model_artifacts
    names = ['model-a', 'model-b']
    monkeypatch.setattr(model_artifacts, 'resolve_candidate', lambda planner, name: entries[names.index(name)])
    result = history.planner.collect_model_plans(source, models=names, configuration=history.config)
    rows = list(iter_records(history.planner, by_role(result, 'plans-index')))
    assert len(rows) == 1 and rows[0]['simulate']
    active = read_json(history.planner, rows[0]['reference'])['active_learning']
    assert all(active['flags'][key] for key in history.config['selection_priority'])
    assert active['criteria']['pareto_improvement']['per_model_hvi'] == [1., 0.]
    assert active['criteria']['pareto_improvement']['mean_hvi'] == .5
    assert active['evidence']['datasets'][0]['manifest_ref']['sha256']
    assert history.data.calls == before
    again = history.planner.collect_model_plans(source, models=names, configuration=history.config)
    assert list(iter_records(history.planner, by_role(again, 'plans-index'))) == rows
    history.planner.artifact_store.save(history.planner.project.name, history.planner.project)
    reopened = history.planner.artifact_store.open(history.planner.project.name)
    assert reopened.get_item(result.name).configuration['dataset_aggregation'] == history.config
    assert any(row.get('operation') == 'collect_model_plans' for row in history.planner.journal.entries)
    assert not list(history.planner.run_directory.glob('active-selection-*'))


@pytest.mark.parametrize('field,value', [('max_episodes', 1), ('max_instances', 0)])
def test_evidence_budget_precedes_weights_and_cleans_sqlite(history, monkeypatch, field, value):
    config = deepcopy(history.config)
    config['evidence'][field] = value
    entries = model_entries()
    # Use history-only to isolate this budget from unused objective contracts.
    config.pop('pareto_improvement'); config.pop('physical_boundary')
    config['selection_priority'] = ['prediction_error']
    for entry in entries:
        entry.contract.update(regression_heads=['resource:temperature_k'], head_label_sources={
            'resource:temperature_k': {'trained': True, 'label_source': history.sources['resource:temperature_k']}})
    monkeypatch.setattr(inference, 'ModelBundle', lambda *a: pytest.fail('History budget reached weights'))
    with pytest.raises(PlannerError, match='AGGREGATION_(EVIDENCE_BUDGET|CONFIG_INVALID)'):
        aggregation.collect_model_plans(history.planner, TrainingInstances(name='next', artifacts=[history.teachers.instances_ref]), entries, config)
    assert not list(history.planner.run_directory.glob('active-selection-*'))


def test_selected_sources_must_match_saved_manifest(history):
    sources = deepcopy(history.sources)
    sources['resource:temperature_k']['fidelity'] = 'another'
    with sqlite3.connect(':memory:') as database, pytest.raises(PlannerError, match='LABEL_SOURCE_CONFLICT'):
        active_evidence.ActiveEvidence(history.planner, database, history.config, sources)


def test_candidate_cannot_reuse_heldout_physical_input(history):
    item, database = evidence(history)
    try:
        database.execute("UPDATE evidence_partitions SET split='test'")
        with pytest.raises(PlannerError, match='TRAINING_SPLIT_LEAKAGE'):
            item.instance(history.intent, 'new-family')
    finally: database.close()


def replace_history(history, mutate):
    """Новый immutable датасет из изменённой буквальной записи, без исполнителей."""
    rows = list(iter_records(history.planner, by_role(history.teachers, 'plans-index')))
    for index, row in enumerate(rows):
        episode = read_json(history.planner, row['reference'])
        mutate(index, episode)
        row['reference'] = publish_json(history.planner, 'fixture-episode', episode).to_dict()
    ref, _ = publish_records(history.planner, 'plans-index', rows)
    source = TeacherPlans(name='changed-history', instances_ref=history.teachers.instances_ref, artifacts=[ref])
    dataset = history.planner.build_dataset(source, max_pairs_per_instance=0)
    config = deepcopy(history.config)
    config['evidence']['datasets'] = [dataset.name]
    return config


def test_history_ood_does_not_count_as_zero_error(history):
    def change(index, episode):
        plan = read_json(history.planner, episode['plan_ref'])
        plan['active_learning']['ensemble_predictions'] = [None, None]
        episode['plan_ref'] = publish_json(history.planner, 'on-policy-plan', plan).to_dict()
    item, database = evidence(history, replace_history(history, change))
    try:
        errors = item.instance(history.intent, 'family')[1]
        assert not errors['available'] and not errors['selected']
        assert errors['heads']['resource:temperature_k']['maximum_absolute_error'] is None
    finally: database.close()


@pytest.mark.parametrize('damage', ['actions', 'source', 'models'])
def test_historical_predictions_must_belong_to_same_plan_and_quantity(history, damage):
    def change(index, episode):
        plan = read_json(history.planner, episode['plan_ref'])
        if damage == 'actions': plan['actions'][0]['start_s'] += 1.
        elif damage == 'source': plan['active_learning']['prediction_sources']['resource:temperature_k']['unit'] = 'mK'
        else: plan['active_learning']['models'][1] = 'x'*64
        episode['plan_ref'] = publish_json(history.planner, 'on-policy-plan', plan).to_dict()
    with sqlite3.connect(':memory:') as database, pytest.raises(PlannerError, match='AGGREGATION_EVIDENCE_INVALID|LABEL_SOURCE_CONFLICT'):
        active_evidence.ActiveEvidence(history.planner, database, replace_history(history, change), history.sources)


def test_archive_limit_precedes_numpy_and_never_truncates(history, monkeypatch):
    def change(index, episode):
        # Two literal declared objective values for one input, not a physics calculation.
        episode['metrics']['objective:time'] = float(2 + index)
        episode.update(label_groups(episode))
    config = replace_history(history, change)
    monkeypatch.setattr(active_evidence, 'HypervolumeImprovement', lambda *a: pytest.fail('Oversized archive reached arrays'))
    with sqlite3.connect(':memory:') as database, pytest.raises(PlannerError, match='AGGREGATION_EVIDENCE_BUDGET'):
        active_evidence.ActiveEvidence(history.planner, database, config, history.sources)


def test_heldout_episode_bodies_never_read(history, manifest_factory, monkeypatch):
    planner, make = manifest_factory
    planner.registry.plugins = fixture_registry().plugins
    heldout, _ = make(prefix='heldout', splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    refs = {row['reference']['sha256'] for row in iter_records(planner, by_role(heldout, 'episodes-index')) if row['split'] != 'train'}
    config = deepcopy(history.config)
    config['evidence'].update(datasets=[history.dataset.name, heldout.name], max_episodes=7, max_instances=5)
    original = active_evidence.read_json
    def checked(context, reference):
        sha = reference['sha256'] if isinstance(reference, dict) else reference.sha256
        assert sha not in refs, 'Held-out label was opened'
        return original(context, reference)
    monkeypatch.setattr(active_evidence, 'read_json', checked)
    item, database = evidence(history, config)
    try:
        assert item.stats['heldout_skipped'] == 3 and item.stats['comparison_records'] == 4
        assert item.instance(history.intent, 'family')[1]['selected']
    finally: database.close()


def test_repeated_episode_across_datasets_counted_once_and_sources_identified(history):
    # A distinct dataset manifest can contain the same immutable episodes.
    source = history.teachers.clone()
    source.configuration = {'fixture_variant': 'same-episodes'}
    second = history.planner.build_dataset(source, max_pairs_per_instance=0)
    assert second.manifest['dataset_id'] != history.dataset.manifest['dataset_id']
    config = deepcopy(history.config)
    config['evidence'].update(datasets=[history.dataset.name, second.name], max_episodes=4, max_instances=2)
    item, database = evidence(history, config)
    try:
        assert item.stats['episodes_read'] == 4 and item.stats['comparison_records'] == 4
        assert len(item.snapshots) == 2
        first, connection = evidence(history)
        try: assert item.provenance()['identity'] != first.provenance()['identity']
        finally: connection.close()
    finally: database.close()
