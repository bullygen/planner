"""Training §7: literal proposals, без модели, L3/L4 или native solver."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.plugins.training.core.storage import by_role, iter_records, read_json
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.workflow import aggregation
from tests.planner.training.graph_transformer.environment.test_training_teacher_contract import teacher_fixture


@pytest.mark.parametrize('field,value,distinct', [
    ('parameters', {'angle_rad': .25, 'mode': 'fine'}, True),
    ('resources', ['another-detector'], True),
    ('kind', 'another-mode', True),
    ('target_id', 'another-target', True),
    ('locked', True, True),
    ('block_id', 'another-block', True),
    ('name', 'another-record-id', False),
    ('provenance', {'comment': 'another description'}, False)])
def test_distinct_actions_are_retained_and_selected_without_inventing_physics(teacher_fixture, monkeypatch, field, value, distinct):
    data = teacher_fixture
    entry = NS(state='EXPERIMENTAL', contract={'weights_sha256': 'a'*64, 'parameter_count': 1, 'regression_heads': [],
        'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking']})
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: NS(contract=entry.contract, ood=lambda *args, **kwargs: {'detected': False}))
    monkeypatch.setattr(inference, 'value_prediction', lambda *args, **kwargs: {'metrics': {}})
    original = data.intent.to_dict()

    def proposal(planner, bundle, intent, graph, config):
        plan = data.engine.plan(intent)
        setattr(plan.actions[0], field, deepcopy(value))
        return ([{'actions': plan.actions}], {})

    monkeypatch.setattr(inference, 'decode_proposals', proposal)
    config = {'max_ensemble_parameters': 1, 'max_instances': 1, 'max_proposals_per_model': 1,
              'max_rollouts': 1, 'selection_priority': ['disagreement'], 'search': {}, 'seed': 7}
    result = aggregation.collect_model_plans(data.planner, data.instances(), [entry], config)
    rows = list(iter_records(data.planner, by_role(result, 'plans-index')))
    plans = [read_json(data.planner, row['reference']) for row in rows]
    assert len(plans) == (2 if distinct else 1)
    assert plans[0]['generator_id'] == 'REFERENCE_SOLVER' and not plans[0]['active_learning']['flags']['disagreement']
    assert not rows[0]['simulate']
    if distinct:
        assert plans[1]['generator_id'] == 'NEURAL_POLICY' and plans[1]['active_learning']['flags']['disagreement']
        assert plans[1]['actions'][0][field] == value
        assert rows[1]['simulate'] is (plans[1]['status'] == 'FEASIBLE')
        assert not rows[1].get('evaluation_ref')
    assert data.intent.to_dict() == original

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
