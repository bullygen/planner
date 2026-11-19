"""Training §35: literal сеть, два действия, готовый repair; без native/обучения."""

import json
from copy import deepcopy

import pytest
import torch

from planner.domain import Action
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.inference import inference_request
from planner.plugins.training.graph_transformer.inference.inference_context import make_context
from planner.plugins.training.graph_transformer.model.graph import STATE_FEATURES
from tests.planner.training.graph_transformer.inference.test_training_inference_modes import policy_fixture

# Capture before runtime_fixture replaces the function with literal predictions.
value_prediction = inference.value_prediction


@pytest.fixture
def protocol(policy_fixture, monkeypatch):
    data = policy_fixture
    data.bundle.contract['weights_sha256'] = 'a'*64
    data.entry.contract = deepcopy(data.bundle.contract)
    data.planner.project.set_item(data.entry.name, data.entry)
    original = type(data.model).__call__
    data.states = []
    def forward(model, graph, states, previous, masks=None, *, encoded=None):
        data.states.append((states.detach().clone(), previous.tolist(), masks.detach().clone() if masks is not None else None))
        if encoded is None:
            return {'l2_values': torch.tensor([[0., 0., 1.]] * len(states))}
        return original(model, graph, states, previous, masks, encoded=encoded)
    monkeypatch.setattr(type(data.model), '__call__', forward)
    monkeypatch.setattr(inference, 'value_prediction', value_prediction)
    def request(prefix=(), *, features=None):
        return {'schema_version': 'planner-inference-request-1.0', 'model_id': 'literal',
            'scenario': data.intent.to_dict(), **make_context(data.planner, data.intent, prefix, features=features),
            'search': {'mode': 'beam', 'beam_width': 2, 'top_k': 2},
            'fallback': {'engine': 'laboratory-baseline', 'on_ood': True, 'on_failure': True}}
    data.request = request
    return data


def test_public_request_runs_real_decoder_and_returns_named_json(protocol):
    data = protocol
    request = data.request()
    before = deepcopy(request)
    response = inference_request.infer_request(data.planner, request)
    assert request == before and response['schema_version'] == 'planner-inference-response-1.0'
    assert [row['goal_id'] for row in response['plan']] == ['z', 'a']
    assert response['model_predictions']['metrics'] == {'objective:score': 12.}
    assert response['model_predictions']['p_simulation_success'] is None
    assert response['repair'] == {'used': True, 'engine': 'laboratory-baseline'}
    assert response['final_validation_required'] and response['status'] == 'FEASIBLE'
    assert response['search_statistics']['search']['completed_proposals'] == 2
    assert response['model_weights_sha256'] == 'a'*64
    assert data.events == [('repair', 'neural-proposal')]


def test_partial_plan_and_current_state_reach_policy_and_final_prediction(protocol):
    data = protocol
    prefix = [Action(name='z', goal_id='z', target_id='z', kind='sample', start_s=0., duration_s=1.)]
    features = make_context(data.planner, data.intent, prefix)['current_state']['features']
    features['temperature_k'] = 17.
    request = data.request(prefix, features=features)
    result = inference_request.propose_request(data.planner, request)
    assert result.actions[0].to_dict() == prefix[0].to_dict()
    assert result.scenario.config['locked_actions'] == [prefix[0].to_dict()]
    assert result.scenario.config['past_until_s'] == 1.
    assert len(result.actions) == 2
    position = 2 * STATE_FEATURES.index('temperature_k')
    # Both the first policy step and value on the repaired full plan receive 17 K.
    assert data.states[0][1] == [0]
    assert data.states[0][0][-1, position:position+2].tolist() == [17., 1.]
    assert data.states[-1][0][1, position:position+2].tolist() == [17., 1.]
    assert data.states[0][2][-1].tolist() == request['valid_action_mask']['allowed']
    # Unmeasured future physical state stays unknown instead of carrying 17 K forward.
    assert data.states[-1][0][-1, position+1] == 0.
    assert data.events == [('repair', 'neural-proposal')]


@pytest.mark.parametrize('damage', ['mask', 'mask_ids', 'state_hash', 'mask_hash', 'feature_schema', 'unknown_feature',
    'time', 'remaining', 'fraction', 'nan', 'prefix_unknown', 'prefix_duplicate', 'prefix_outside',
    'model_id', 'search_extra', 'bool_budget', 'float_budget', 'engine'])
def test_invalid_request_never_loads_weights_or_calls_solver(protocol, monkeypatch, damage):
    data = protocol
    request = data.request()
    if damage == 'mask': request['valid_action_mask']['allowed'][0] = False
    elif damage == 'mask_ids': request['valid_action_mask']['goal_ids'].reverse()
    elif damage == 'state_hash': request['current_state']['context_sha256'] = '0'*64
    elif damage == 'mask_hash': request['valid_action_mask']['context_sha256'] = '0'*64
    elif damage == 'feature_schema': request['current_state']['schema_version'] = 'old'
    elif damage == 'unknown_feature': request['current_state']['features']['magic'] = 1.
    elif damage == 'time': request['current_state']['features']['elapsed_s'] = -1.
    elif damage == 'remaining': request['current_state']['features']['remaining_s'] = 1.
    elif damage == 'fraction': request['current_state']['features']['selected_fraction'] = 1.
    elif damage == 'nan': request['current_state']['features']['temperature_k'] = float('nan')
    elif damage.startswith('prefix_'):
        action = Action(name='z', goal_id='z', target_id='z', kind='sample', start_s=0., duration_s=1.).to_dict()
        if damage == 'prefix_unknown': action['goal_id'] = 'missing'
        elif damage == 'prefix_outside': action['start_s'] = 10000.
        request['partial_plan'] = [action]* (2 if damage == 'prefix_duplicate' else 1)
    elif damage == 'model_id': request['model_id'] = 'missing'
    elif damage == 'search_extra': request['search']['made_up'] = 7
    elif damage == 'bool_budget': request['search']['beam_width'] = True
    elif damage == 'float_budget': request['search']['top_k'] = 1.5
    else: request['fallback']['engine'] = 'gds'
    monkeypatch.setattr(inference, 'ModelBundle', lambda *a, **kw: pytest.fail('Invalid request reached weights'))
    with pytest.raises(PlannerError):
        inference_request.infer_request(data.planner, request)
    assert data.events == [] and data.model.encodes == 0


@pytest.mark.parametrize('kind', ['ood', 'failure'])
@pytest.mark.parametrize('enabled', [True, False])
def test_fallback_policy_is_executed_and_never_allows_bad_model(protocol, monkeypatch, kind, enabled):
    data = protocol
    request = data.request()
    request['fallback']['on_' + kind] = enabled
    if kind == 'ood': data.bundle.ood = lambda *a, **kw: {'detected': True, 'score': 3., 'reasons': ['literal']}
    else: data.model.damage = 'exception'
    if not enabled:
        with pytest.raises(PlannerError, match='MODEL_FALLBACK_DISABLED'):
            inference_request.infer_request(data.planner, request)
        assert not data.events
        return
    result = inference_request.infer_request(data.planner, request)
    assert result['search_statistics']['fallback']['used']
    assert result['model_predictions'] == {} and not result['repair']['used']
    assert result['final_validation_required'] and data.events == [('plan', 42)]


def test_broken_repair_cannot_change_prefix(protocol, monkeypatch):
    data = protocol
    prefix = [Action(name='z', goal_id='z', target_id='z', kind='sample', start_s=0., duration_s=1.)]
    original = data.solver.repair
    def broken(engine, plan, feedback):
        result = original(engine, plan, feedback)
        result.actions[0].start_s += 1.
        return result
    monkeypatch.setattr(data.solver, 'repair', broken)
    with pytest.raises(PlannerError, match='INFERENCE_PREFIX_CHANGED'):
        inference_request.infer_request(data.planner, data.request(prefix))


def test_msb_request_persists_response_without_new_operation_or_native(protocol):
    data = protocol
    request = data.request()
    result = data.planner.propose(data.intent, request=request)
    assert result.diagnostics['inference_response_metadata']['request_sha256']
    assert 'plan' not in result.diagnostics['inference_response_metadata']
    assert data.intent.scenario.config.get('past_until_s') is None
    data.planner.artifact_store.save(data.planner.project.name, data.planner.project)
    restored = data.planner.artifact_store.open(data.planner.project.name)
    assert inference_request.inference_response(restored.get_item(result.name)) == inference_request.inference_response(result)
    assert any(row.get('operation') == 'propose' for row in data.planner.journal.entries)
    result.actions[0].start_s += 1.
    with pytest.raises(PlannerError, match='INFERENCE_RESPONSE_STALE'):
        inference_request.inference_response(result)


def test_msb_cannot_substitute_another_intent_or_two_configuration_sources(protocol):
    data = protocol
    request = data.request()
    request['scenario']['seed'] += 1
    with pytest.raises(Exception, match='INFERENCE_REQUEST_INVALID'):
        data.planner.propose(data.intent, request=request)
    with pytest.raises(Exception, match='INFERENCE_REQUEST_INVALID'):
        data.planner.propose(data.intent, request=data.request(), model_entry=data.entry.name, configuration={})
    assert not data.events


def test_complete_prefix_only_emits_eos_and_is_not_repeated(protocol):
    data = protocol
    prefix = [Action(name=name, goal_id=name, target_id=name, kind='sample', start_s=float(index), duration_s=1.)
              for index, name in enumerate(('z', 'a'))]
    response = inference_request.infer_request(data.planner, data.request(prefix))
    assert response['plan'] == [action.to_dict() for action in prefix]
    assert response['search_statistics']['search']['expansions'] == 1
    assert data.states[0][1] == [0, 1]


def test_later_past_boundary_does_not_invent_measurement(protocol):
    data = protocol
    data.intent.scenario.config['past_until_s'] = 2.
    context = make_context(data.planner, data.intent)
    assert context['current_state']['features']['elapsed_s'] == 2.
    assert context['current_state']['features']['temperature_k'] is None
    request = data.request()
    request['current_state']['features'].update(elapsed_s=1., remaining_s=data.intent.scenario.horizon_s-1.)
    with pytest.raises(PlannerError, match='INFERENCE_REQUEST_INVALID'):
        inference_request.infer_request(data.planner, request)
    assert not data.events


def test_solver_cannot_add_unrequested_action_in_past(protocol, monkeypatch):
    data = protocol
    prefix = [Action(name='z', goal_id='z', target_id='z', kind='sample', start_s=0., duration_s=1.)]
    original = data.solver.repair
    def broken(engine, plan, feedback):
        result = original(engine, plan, feedback)
        result.actions[1].start_s = 0.
        return result
    monkeypatch.setattr(data.solver, 'repair', broken)
    with pytest.raises(PlannerError, match='INFERENCE_PREFIX_CHANGED'):
        inference_request.infer_request(data.planner, data.request(prefix))


def test_incomplete_locked_history_is_rejected_before_weights(protocol, monkeypatch):
    data = protocol
    fixed = Action(name='z', goal_id='z', target_id='z', kind='sample', start_s=0., duration_s=1.)
    data.intent.scenario.config.update(past_until_s=1., locked_actions=[fixed.to_dict()])
    request = data.request()
    monkeypatch.setattr(inference, 'ModelBundle', lambda *a, **kw: pytest.fail('Incomplete prefix reached weights'))
    with pytest.raises(PlannerError, match='INFERENCE_REQUEST_INVALID'):
        inference_request.infer_request(data.planner, request)


def test_same_model_id_cannot_choose_latest_checkpoint(protocol):
    data = protocol
    second = data.entry.clone()
    second.name = 'another-checkpoint'
    data.planner.project.add_item(second)
    with pytest.raises(PlannerError, match='MODEL_ENTRY_REQUIRED'):
        inference_request.infer_request(data.planner, data.request())
    assert not data.events


def test_json_sorted_keys_preserve_explicit_action_dictionary_and_prefix(protocol):
    data = protocol
    request = data.request()
    transported = json.loads(json.dumps(request, sort_keys=True))
    assert list(transported['scenario']['goals']['items']) == ['a', 'z']
    assert transported['valid_action_mask']['goal_ids'] == ['z', 'a']
    result = data.planner.propose(data.intent, request=transported)
    assert [action.goal_id for action in result.actions] == ['z', 'a']

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture  # noqa: F401 - pytest fixture dependency
