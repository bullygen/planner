"""Training §30: заданные прогнозы и планы; веса, обучение и native не запускаются."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import TrainingInstances
from planner.errors import PlannerError
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.workflow import aggregation
from tests.planner.training.graph_transformer.environment.test_training_teacher_contract import teacher_fixture


def model_entries():
    source = {'tier': 'fast', 'stage': 'L2', 'field': 'plan.end_s', 'fidelity': 'scheduled', 'unit': 's'}
    return [NS(state='EXPERIMENTAL', contract={'weights_sha256': char*64, 'parameter_count': 1,
        'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking'],
        'regression_heads': ['duration_s'], 'head_label_sources': {'duration_s': {
            'trained': True, 'label_source': deepcopy(source), 'train_label_count': index+1}}})
        for index, char in enumerate('ab')]


def selection(**changes):
    return {'max_ensemble_parameters': 2, 'max_instances': 1, 'max_proposals_per_model': 1,
            'max_rollouts': 2, 'selection_priority': ['model_disagreement'], 'search': {}, 'seed': 7, **changes}


@pytest.mark.parametrize('field,value', [
    ('max_ensemble_parameters', 0), ('max_instances', 0), ('max_instances', 1_000_001),
    ('max_proposals_per_model', 0), ('max_proposals_per_model', 257), ('max_rollouts', -1), ('seed', -1),
    ('max_ensemble_parameters', True), ('max_rollouts', 1.5), ('max_instances', '2'), ('seed', None),
])
def test_invalid_budget_fails_before_weights_teacher_or_publication(tmp_path, monkeypatch, field, value):
    def forbidden(*args, **kwargs):
        pytest.fail('Invalid configuration reached work or publication')
    for name in ('prepare_teacher', 'publish_json', 'publish_records'):
        monkeypatch.setattr(aggregation, name, forbidden)
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    planner = NS(artifact_store=object(), run_directory=tmp_path)
    with pytest.raises(PlannerError, match='AGGREGATION_CONFIG_INVALID') as error:
        aggregation.collect_model_plans(planner, None, model_entries(), selection(**{field: value}))
    assert error.value.details['field'] == field
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('change', [
    {'selection_priority': 'ood'}, {'selection_priority': [['ood']]}, {'selection_priority': ['ood', 'ood']},
    {'selection_priority': ['pareto_improvement']}, {'search': None}, {'variance_thresholds': []},
    {'variance_thresholds': {'duration_s': True}}, {'variance_thresholds': {'duration_s': float('nan')}},
    {'variance_thresholds': {'duration_s': -1.}}, {'variance_thresholds': {'unknown': 1.}},
    {'window_boundary_s': True}, {'window_boundary_s': float('inf')},
    {'selection_priority': ['window_boundary']}])
def test_invalid_criteria_fail_before_model_load(tmp_path, monkeypatch, change):
    def forbidden(*args, **kwargs): pytest.fail('Invalid criteria reached model loading')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    with pytest.raises(PlannerError, match='AGGREGATION_CONFIG_INVALID'):
        aggregation.collect_model_plans(NS(artifact_store=object(), run_directory=tmp_path), None,
                                        model_entries(), selection(**change))


@pytest.mark.parametrize('damage', ['unit', 'fidelity', 'field', 'producer', 'definition', 'untrained', 'missing'])
def test_same_named_incomparable_heads_cannot_drive_uncertainty(tmp_path, monkeypatch, damage):
    entries = model_entries()
    label = entries[1].contract['head_label_sources']['duration_s']
    if damage == 'untrained': label['trained'] = False
    elif damage == 'missing': label['label_source'] = None
    else: label['label_source'][damage] = 'different'
    def forbidden(*args, **kwargs): pytest.fail('Incomparable heads reached model loading')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    with pytest.raises(PlannerError, match='AGGREGATION_CONFIG_INVALID'):
        aggregation.collect_model_plans(NS(artifact_store=object(), run_directory=tmp_path), None, entries,
            selection(selection_priority=['high_uncertainty'], variance_thresholds={'duration_s': 1.}))


@pytest.fixture
def collect(teacher_fixture, monkeypatch):
    data = teacher_fixture
    entries = model_entries()
    calls = []
    def run(*, shifts=(2., 4.), predictions=(1., 3.), ood=(), config=None, instances=None):
        def bundle(planner, entry):
            index = entries.index(entry)
            return NS(contract=entry.contract, index=index, ood=lambda *args, **kwargs: {'detected': index in ood})
        monkeypatch.setattr(inference, 'ModelBundle', bundle)
        def proposals(planner, model, intent, graph, options):
            assert model.index not in ood
            calls.append(('propose', model.index))
            actions = data.engine.plan(intent).actions
            for action in actions:
                action.start_s += shifts[model.index]
                action.name += str(model.index)  # Служебный ID не создаёт нового решения.
            return [{'actions': actions}, {'actions': deepcopy(actions)}], {}
        monkeypatch.setattr(inference, 'decode_proposals', proposals)
        def predict(model, *args, **kwargs):
            assert model.index not in ood
            calls.append(('predict', model.index))
            return {'metrics': {'duration_s': predictions[model.index]}}
        monkeypatch.setattr(inference, 'value_prediction', predict)
        result = aggregation.collect_model_plans(data.planner, instances or data.instances(), entries, config or selection())
        rows = list(iter_records(data.planner, by_role(result, 'plans-index')))
        records = [read_json(data.planner, row['reference']) for row in rows]
        assert not list(data.planner.run_directory.glob('active-selection-*.sqlite*'))
        assert all('evaluation_ref' not in row for row in rows)
        return result, rows, records
    return NS(run=run, entries=entries, data=data, calls=calls)


@pytest.mark.parametrize('shifts,members,flags', [
    ((0., 0.), [['a', 'b']], [False]),
    ((0., 2.), [['a'], ['b']], [True, True]),
    ((2., 2.), [[], ['a', 'b']], [False, False]),
    ((2., 4.), [[], ['a'], ['b']], [False, True, True])])
def test_exact_proposal_membership_survives_deduplication(collect, shifts, members, flags):
    _, rows, records = collect.run(shifts=shifts, config=selection(max_proposals_per_model=2))
    assert len(records) == len(members)
    for record, expected, flag, row in zip(records, members, flags, rows):
        active = record['active_learning']
        assert active['proposal_models'] == [char*64 for char in expected]
        assert active['eligible_models'] == ['a'*64, 'b'*64]
        assert active['model_disagreement_available']
        assert active['flags']['model_disagreement'] is flag
        assert row['simulate'] is flag
    assert records[0]['generator_id'] == 'REFERENCE_SOLVER'
    assert [record['active_learning']['flags']['disagreement'] for record in records] == [False]+[True]*(len(records)-1)


@pytest.mark.parametrize('threshold,selected', [(2., 0), (1.9, 2)])
def test_sample_variance_in_original_units_and_strict_threshold(collect, threshold, selected):
    result, rows, records = collect.run(config=selection(selection_priority=['high_uncertainty'],
                                                        variance_thresholds={'duration_s': threshold}))
    assert result.provenance['selected_rollouts'] == sum(row['simulate'] for row in rows) == selected
    for record in records:
        active = record['active_learning']
        assert active['ensemble_variance'] == {'duration_s': 2.}  # [(1−2)²+(3−2)²]/(2−1)
        assert active['variance_sources']['duration_s']['unit'] == 's'
        assert active['variance_excluded'] == {}
        assert active['flags']['high_uncertainty'] is (threshold < 2.)


def test_incompatible_unselected_head_remains_unknown_with_reason(collect):
    collect.entries[1].contract['head_label_sources']['duration_s']['label_source']['unit'] = 'min'
    _, _, records = collect.run()
    for record in records:
        active = record['active_learning']
        assert active['ensemble_variance'] is None and active['variance_sources'] == {}
        assert active['variance_excluded'] == {'duration_s': 'different_label_source'}
        assert not active['flags']['high_uncertainty']


def test_ood_model_is_not_treated_as_a_disagreeing_vote_or_zero_variance(collect):
    _, rows, records = collect.run(ood=(1,), config=selection(selection_priority=['ood']))
    assert len(records) == 2 and all(row['simulate'] for row in rows)
    assert all(index == 0 for _, index in collect.calls)
    for record in records:
        active = record['active_learning']
        assert active['flags']['ood'] and not active['flags']['model_disagreement']
        assert not active['model_disagreement_available'] and active['eligible_models'] == ['a'*64]
        assert active['ensemble_variance'] is None and active['ensemble_predictions'][1] is None


@pytest.mark.parametrize('threshold,expected', [(0., [True, False, False]), (2., [True, True, False])])
def test_window_margin_uses_seconds_including_equality(collect, threshold, expected):
    _, rows, records = collect.run(config=selection(selection_priority=['window_boundary'], window_boundary_s=threshold))
    assert [record['active_learning']['window_margin_s'] for record in records] == [0., 2., 4.]
    assert [row['simulate'] for row in rows] == expected


def test_variance_overflow_does_not_publish_infinite_uncertainty(collect):
    with pytest.raises(PlannerError, match='MODEL_PREDICTION_INVALID'):
        collect.run(predictions=(1e308, -1e308))
    assert not list(collect.data.planner.run_directory.glob('active-selection-*.sqlite*'))


def test_changing_another_ensemble_member_changes_record_identity(collect):
    _, first, records = collect.run()
    collect.entries[1].contract['weights_sha256'] = 'c'*64
    _, second, changed = collect.run()
    assert records[0]['actions'] == changed[0]['actions']
    assert {row['plan_id'] for row in first}.isdisjoint(row['plan_id'] for row in second)
    assert all(row['active_learning']['models'] == ['a'*64, 'c'*64] for row in changed)


@pytest.mark.parametrize('budget', [0, 2, 10**30])
def test_family_allocation_obeys_budget_and_repeats_exactly(collect, budget):
    data = collect.data
    def inputs():
        for name, family in [('first', 'a-family'), ('second', 'a-family'), ('third', 'b-family')]:
            record = deepcopy(data.record)
            record.update(instance_id=name, instance_family_id=family)
            ref = publish_json(data.planner, 'training-instance', record)
            yield {'instance_id': name, 'family_id': family, 'split': 'train', 'reference': ref.to_dict()}
    index, _ = publish_records(data.planner, 'instances-index', inputs())
    instances = TrainingInstances(name='three-ready-inputs', artifacts=[index])
    config = selection(max_instances=3, max_rollouts=budget)
    result, rows, records = collect.run(config=config, instances=instances)
    selected = [row for row in rows if row['simulate']]
    assert len(rows) == 9 and len(selected) == min(budget, 6) == result.provenance['selected_rollouts']
    if budget == 2:
        assert sorted(row['family_id'] for row in selected) == ['a-family', 'b-family']
    assert all(record['status'] == 'FEASIBLE' for record in records)
    _, repeated, _ = collect.run(config=config, instances=instances)
    assert rows == repeated and config == selection(max_instances=3, max_rollouts=budget)

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
