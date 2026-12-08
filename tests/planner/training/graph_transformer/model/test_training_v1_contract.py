"""Training §50: штатный supervised путь, квоты и внешний checker на готовых данных."""

from types import SimpleNamespace as NS

import pytest

from planner.domain import ScheduleCandidate, TeacherPlans
from planner.errors import PlannerError
from planner.plugins.training.core.storage import by_role, iter_records, publish_json, publish_records
from planner.plugins.training.graph_transformer.data import production as dataset
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.learning import optimization
from planner.plugins.training.graph_transformer.learning import trainer as learning
from tests.planner.fixtures.training import smoke_training_configuration
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory


def test_pure_rl_is_not_a_training_stage():
    config = smoke_training_configuration()
    config['stages'] = [{'name': 'pure_rl', 'epochs': 1}]
    with pytest.raises(PlannerError, match='TRAINING_STAGE_ORDER'):
        optimization.training_schedule(config, learning.STAGES)


@pytest.mark.parametrize('budget,per_instance,expected', [(0, 1, []), (3, 1, [0, 2, 4]), (8, 0, []), (8, 1, [0, 2, 4, 6])])
def test_expensive_selection_is_deterministic_bounded_and_keeps_unselected_records(input_factory, budget, per_instance, expected):
    planner, _ = input_factory
    rows = []
    for instance in ('a', 'b'):
        for generator in ('GDS', 'GDS_PERTURBED'):
            for seed in (1, 2):
                ref = publish_json(planner, 'ready-plan', {'generator_id': generator, 'seed': seed})
                rows.append({'instance_id': instance, 'reference': ref.to_dict()})
    reference, _ = publish_records(planner, 'plans-index', rows)
    instances, _ = publish_records(planner, 'instances-index', [])
    teachers = TeacherPlans(name='ready', instances_ref=instances, artifacts=[reference])
    selected = dataset.select_simulation_batch(planner, teachers, max_rollouts=budget, per_instance=per_instance)
    output = list(iter_records(planner, by_role(selected, 'plans-index')))
    assert len(output) == len(rows) == 8
    assert [i for i, row in enumerate(output) if row['simulate']] == expected
    assert all(row['include_in_dataset'] is True for row in output)
    assert [{k: v for k, v in row.items() if k not in ('simulate', 'include_in_dataset')} for row in output] == rows
    repeated = dataset.select_simulation_batch(planner, teachers, max_rollouts=budget, per_instance=per_instance)
    assert repeated.to_dict() == selected.to_dict()
    assert selected.provenance['selected_rollouts'] == len(expected)


@pytest.mark.parametrize('field,value', [
    ('max_rollouts', -1), ('per_instance', -1),
    ('max_rollouts', True), ('per_instance', .5), ('max_rollouts', '2'), ('per_instance', float('inf')),
])
def test_invalid_rollout_budget_is_rejected_before_reading_plans(value, field):
    config = {'max_rollouts': 2, 'per_instance': 1, field: value}
    with pytest.raises(PlannerError, match='SIMULATION_BUDGET_INVALID'):
        dataset.select_simulation_batch(None, None, **config)


@pytest.mark.parametrize('mode', ['neural_proposal_gds_repair', 'neural_guided_search'])
@pytest.mark.parametrize('accepted', [True, False])
def test_neural_proposal_cannot_certify_itself_or_bypass_external_repair(input_factory, monkeypatch, mode, accepted):
    planner, make = input_factory
    intent, record = make()
    intent.scenario.sandbox = True
    entry = NS(state='EXPERIMENTAL')
    bundle = NS(contract={'model_id': 'literal'}, ood=lambda *args, **kwargs: {'detected': False})
    monkeypatch.setattr(inference, 'build_graph', lambda *args, **kwargs: record['graph'])
    monkeypatch.setattr(inference, 'decode_proposals', lambda *args: ([{'actions': [], 'log_probability': 0.}], {}))
    checked = ScheduleCandidate(name='external', scenario=intent.scenario.clone(), goals=intent.goals.clone(),
                                status='FEASIBLE' if accepted else 'INFEASIBLE')
    baseline, repairs, fallbacks = NS(diagnostics={}), [], []
    def repair(proposal, feedback):
        assert proposal.name == 'neural-proposal' and feedback.name == 'neural-proposal'
        repairs.append(proposal)
        return checked
    def fallback(value):
        fallbacks.append(value)
        return baseline
    result = inference.infer_schedule(planner, entry, intent, {'mode': mode}, bundle=bundle,
                                      scheduler=NS(repair=repair, plan=fallback))
    assert len(repairs) == 1
    assert result is (checked if accepted else baseline)
    assert fallbacks == ([] if accepted else [intent])
    assert result.diagnostics['learned']['repair_calls'] == 1
    assert result.diagnostics['learned']['fallback']['used'] is not accepted

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
