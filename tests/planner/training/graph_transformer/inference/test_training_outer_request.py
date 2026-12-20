"""Training §36: четыре заданных вектора, fake teacher/value/L3; без поиска/обучения."""
import json
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import DynamicConstraintFeedback, PlanEvaluation, ScienceEvaluation, TwinRunResult
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.outer.optimization.learned_selection import rank_predictions
from planner.plugins.outer.optimization.nsga import CandidateIntents, DecisionCodec, history_front
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.training.core.storage import publish_json, read_json
from planner.plugins.training.graph_transformer.evaluation.approval import objective_definitions
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.inference.inference_request import infer_request
from planner.plugins.training.graph_transformer.inference.outer_observations import (
    save_outer_observation,
)
from planner.plugins.training.graph_transformer.inference.outer_request import outer_response

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture
from tests.planner.training.graph_transformer.inference.test_training_outer_fallback import outer_fixture


@pytest.fixture
def outer_protocol(runtime_fixture, monkeypatch):
    data = runtime_fixture
    data.variables = [{'kind': 'preferred_start', 'goal_id': 'z', 'bounds': [0., 4.]}]
    data.bundle.contract['weights_sha256'] = 'a'*64
    data.bundle.contract['head_label_sources']['objective:score']['label_source'] = {
        'definition': objective_definitions(data.intent.snapshot)['score']}
    data.entry.contract = deepcopy(data.bundle.contract)
    data.planner.project.set_item(data.entry.name, data.entry)
    data.loads = []
    def load(*args, **kwargs):
        data.loads.append(kwargs)
        return data.bundle
    monkeypatch.setattr(inference, 'ModelBundle', load)
    monkeypatch.setattr(inference, 'value_prediction', lambda bundle, source, plan, graph, **kwargs: {
        'metrics': {'objective:score': source.decisions['preferred_starts_s']['z']},
        'p_structural_feasible': .75, 'p_simulation_success': .5})
    def request():
        return {'schema_version': 'outer-planner-inference-1.0', 'model_id': 'literal',
            'instance': {'intent': data.intent.to_dict(), 'goal_order': ['z', 'a'], 'variables': deepcopy(data.variables),
                'configuration': {'offspring_multiplier': 4, 'exploration_fraction': 0., 'ood_range_tolerance': 0.},
                'budgets': {'max_candidates': 4, 'max_archive_points': 2, 'max_nodes': 4,
                            'max_parameters': 10, 'max_weight_bytes': 100}, 'generation': 0, 'generation_budget': 2},
            'population': [{'decision_vector': [x]} for x in (0., 1., 2., 3.)],
            'pareto_archive': [], 'objective_preferences': None, 'n_proposals': 1}
    def observation(value=8.):
        candidate = DecisionCodec(data.intent, data.variables).decode([2.])
        plan = check_schedule(data.solver().plan(candidate))  # The fixture repairs the preferred start from 2 to 0.
        evaluation = PlanEvaluation(name='saved', schedule=plan, feasible=True,
            twin=TwinRunResult(name='saved-twin', schedule=plan, success=True,
                executed_actions=plan.actions, feedback=DynamicConstraintFeedback(name='ready')),
            science=ScienceEvaluation(name='saved-science', metrics={'score': value}, metric_units={'score': '1'}),
            objectives={'score': value}, objective_units={'score': '1'})
        return evaluation
    data.request, data.observation = request, observation
    return data


def test_public_value_ranking_uses_lazy_candidates_and_never_promotes_predictions(outer_protocol):
    data = outer_protocol
    request = data.request()
    original = deepcopy(request)
    project_before = data.planner.project.to_dict()
    result = infer_request(data.planner, request)
    assert request == original
    assert result['proposals'] == [{'population_index': 3, 'decision_vector': [3.],
        'predicted_objectives': {'score': 3.}, 'predicted_structural_feasibility': .75,
        'predicted_simulation_success': .5, 'structural_feasible': True, 'final_validation_required': True}]
    assert result['role'] == 'value_ranking' and result['objective_units'] == {'score': '1'}
    assert result['observed_archive'] == [] and result['predictions_are_physical_labels'] is False
    assert result['fallback'] == {'used': False, 'reason': None} and result['final_validation_required']
    assert data.loads == [{'max_parameters': 10, 'max_weight_bytes': 100}]
    assert len(data.events) == 8 and all(row[0] in ('teacher', 'plan') for row in data.events)
    assert data.planner.project.to_dict() == project_before


@pytest.mark.parametrize('damage', ['width', 'bounds', 'rounding', 'nan', 'duplicate', 'numeric_duplicate', 'missing_goal', 'missing_model',
    'goal_order', 'bad_goals', 'candidate_budget', 'archive_budget', 'node_budget', 'proposal_budget', 'generation',
    'float_generation_budget', 'bool_budget', 'float_budget', 'pool_multiplier', 'unknown_weight', 'zero_weight', 'schema'])
def test_preflight_rejects_invalid_request_before_weights_or_teacher(outer_protocol, damage):
    data = outer_protocol
    request = data.request()
    source = request['instance']
    if damage == 'width': request['population'][0]['decision_vector'] = []
    elif damage == 'bounds': request['population'][0]['decision_vector'] = [-1.]
    elif damage == 'rounding':
        source['variables'][0]['type'] = 'int'
        request['population'][0]['decision_vector'] = [.5]
    elif damage == 'nan': request['population'][0]['decision_vector'] = [float('nan')]
    elif damage == 'duplicate': request['population'][0] = deepcopy(request['population'][1])
    elif damage == 'numeric_duplicate': request['population'][1]['decision_vector'] = [0]
    elif damage == 'missing_goal': source['variables'][0]['goal_id'] = 'absent'
    elif damage == 'missing_model': request['model_id'] = 'unknown'
    elif damage == 'goal_order': source['goal_order'] = ['z']
    elif damage == 'bad_goals': source['intent']['goals'] = None
    elif damage == 'candidate_budget': source['budgets']['max_candidates'] = 3
    elif damage == 'archive_budget': source['budgets']['max_archive_points'] = 0
    elif damage == 'node_budget': source['budgets']['max_nodes'] = 1
    elif damage == 'proposal_budget': request['n_proposals'] = 5
    elif damage == 'generation': source['generation'] = 2
    elif damage == 'float_generation_budget': source['generation_budget'] = 2.0
    elif damage == 'bool_budget': source['budgets']['max_parameters'] = True
    elif damage == 'float_budget': source['budgets']['max_parameters'] = 10.0
    elif damage == 'pool_multiplier': source['configuration']['offspring_multiplier'] = 2
    elif damage == 'unknown_weight': request['objective_preferences'] = {'invisible': 1.}
    elif damage == 'zero_weight': request['objective_preferences'] = {'score': 0.}
    else: request['magic'] = 7
    with pytest.raises(PlannerError):
        infer_request(data.planner, request)
    assert not data.loads and not data.events


def test_measured_archive_preserves_repaired_vector_and_exact_saved_objectives(outer_protocol):
    data = outer_protocol
    entry = save_outer_observation(data.planner, data.intent, data.variables, [2.], data.observation())
    assert entry['decision_vector'] == [0.]
    request = data.request()
    request['pareto_archive'] = [entry]
    result = infer_request(data.planner, request)
    assert result['observed_archive'][0]['objectives'] == {'score': 8.}
    assert result['observed_archive'][0]['evaluation_ref'] == entry['evaluation_ref']
    assert result['proposals'][0]['predicted_objectives'] == {'score': 3.}
    assert read_json(data.planner, entry['evaluation_ref'])['requested_vector'] == [2.]


@pytest.mark.parametrize('damage', ['failed_l3', 'missing_l4', 'different_plan', 'different_snapshot',
                                  'different_goal', 'invalid_vector', 'unchecked'])
def test_only_successful_matching_saved_evaluations_enter_archive(outer_protocol, damage):
    data = outer_protocol
    evaluation = data.observation()
    vector = [2.]
    if damage == 'failed_l3': evaluation.twin.success = False
    elif damage == 'missing_l4': evaluation.science = None
    elif damage == 'different_plan':
        evaluation.twin.schedule = evaluation.schedule.clone()
        evaluation.twin.schedule.actions[0].start_s += 1.
    elif damage == 'different_snapshot':
        evaluation.schedule.snapshot.config['initial_temperature_k'] = 500.
        evaluation.schedule.checked_hash = schedule_hash(evaluation.schedule)
    elif damage == 'different_goal':
        evaluation.schedule.goals.get('z').target_id = 'other'
        evaluation.schedule.checked_hash = schedule_hash(evaluation.schedule)
    elif damage == 'invalid_vector': vector = [5.]
    else: evaluation.schedule.checked_hash = None
    with pytest.raises(PlannerError):
        save_outer_observation(data.planner, data.intent, data.variables, vector, evaluation)
    assert not data.loads


@pytest.mark.parametrize('damage', ['vector', 'source', 'requested_vector', 'prediction', 'duplicate', 'dominated', 'checksum'])
def test_archive_damage_is_rejected_before_model(outer_protocol, damage):
    data = outer_protocol
    request = data.request()
    entry = save_outer_observation(data.planner, data.intent, data.variables, [2.], data.observation())
    request['pareto_archive'] = [entry]
    if damage == 'vector': entry['decision_vector'] = [1.]
    elif damage == 'duplicate': request['pareto_archive'].append(deepcopy(entry))
    elif damage == 'dominated':
        request['pareto_archive'].append(save_outer_observation(data.planner, data.intent, data.variables, [2.], data.observation(4.)))
    elif damage == 'checksum': entry['evaluation_ref']['sha256'] = '0'*64
    else:
        body = read_json(data.planner, entry['evaluation_ref'])
        if damage == 'source': body['problem_sha256'] = '0'*64
        elif damage == 'requested_vector': body['requested_vector'] = [500.]
        else: body = {'predictions': {'score': 999.}}
        entry['evaluation_ref'] = publish_json(data.planner, 'invalid', body).to_dict()
    data.events.clear()
    with pytest.raises(PlannerError):
        infer_request(data.planner, request)
    assert not data.loads and not data.events


@pytest.mark.parametrize('damage,reason', [('ood', '0561_L1_CANDIDATE_OOD'), ('load', '0705_MODEL_INFERENCE_FAILED'),
    ('stage', '0567_L1_VALUE_HEAD_NOT_TRAINED'), ('head', '0565_L1_OBJECTIVE_HEAD_NOT_TRAINED'),
    ('source', '0566_L1_OBJECTIVE_SOURCE_MISMATCH'), ('prediction', '0712_MODEL_PREDICTION_INVALID')])
def test_fallback_returns_original_pool_order_without_false_predictions(outer_protocol, monkeypatch, damage, reason):
    data = outer_protocol
    if damage == 'ood': data.bundle.ood = lambda *a, **kw: {'detected': True}
    elif damage == 'load':
        def fail(*a, **kw): raise OSError('Fixture model weights are unavailable')
        monkeypatch.setattr(inference, 'ModelBundle', fail)
    elif damage == 'stage': data.bundle.contract['trained_stages'] = []
    elif damage == 'head': data.bundle.contract['head_label_sources']['objective:score']['trained'] = False
    elif damage == 'source': data.bundle.contract['head_label_sources']['objective:score']['label_source']['definition']['unit'] = 's'
    else: monkeypatch.setattr(inference, 'value_prediction', lambda *a, **kw: {'metrics': {}})
    result = infer_request(data.planner, data.request())
    assert result['fallback'] == {'used': True, 'reason': reason}
    assert result['proposals'][0]['decision_vector'] == [0.]
    assert result['proposals'][0]['predicted_objectives'] is None and result['final_validation_required']


def test_msb_sorted_json_save_export_restore_needs_no_new_operation(outer_protocol, tmp_path):
    from planner import MissionPlanner
    from planner.storage.local_project_store import ProjectStore
    data = outer_protocol
    request = data.request()
    request['pareto_archive'] = [save_outer_observation(data.planner, data.intent, data.variables, [2.], data.observation())]
    request = json.loads(json.dumps(request, sort_keys=True))
    product = data.planner.propose(data.intent, request=request)
    response = outer_response(data.planner, product)
    assert response['proposals'][0]['population_index'] == 3
    assert any(row.get('operation') == 'propose' for row in data.planner.journal.entries)
    data.planner.artifact_store.save(data.planner.project.name, data.planner.project)
    bundle = data.planner.artifact_store.export_bundle(data.planner.project.name, tmp_path/'project.tar.gz')
    store = ProjectStore(tmp_path/'imported')
    restored = store.import_bundle(data.planner.project.name, bundle)
    other = MissionPlanner(restored, registry=data.planner.registry, artifact_store=store, run_directory=tmp_path/'other-runs')
    assert outer_response(other, restored.get_item(product.name)) == response
    assert read_json(other, response['observed_archive'][0]['evaluation_ref'])['evaluation']['objectives'] == {'score': 8.}
    product.data['request_sha256'] = '0'*64
    with pytest.raises(PlannerError): outer_response(data.planner, product)


def test_archive_and_preferences_affect_ranking_but_cannot_become_proposals():
    points = [[1., 9.], [3., 5.], [6., 2.]]
    assert rank_predictions(points, [10, 11, 12]) == [10, 12, 11]
    # The measured point dominates candidate 10, so candidate 12 is ranked first.
    assert rank_predictions(points, [10, 11, 12], archive=[[.5, 6.]]) == [12, 11, 10]
    assert rank_predictions(points, [10, 11, 12], preferences=[0., 1.]) == [12, 11, 10]


def test_candidate_views_decode_only_requested_positions():
    calls = []
    def decode(vector): calls.append(vector); return tuple(vector)
    values = CandidateIntents(NS(decode=decode), [[1.], [2.], [3.]])
    assert not calls and len(values) == 3
    assert values[1] == (2.,) and calls == [[2.]]
    assert list(values) == [(1.,), (2.,), (3.,)]


def test_history_context_contains_only_feasible_true_nondominated_vectors():
    history = [{'F': [[1., 9.], [3., 5.], [6., 2.], [-100., -100.]], 'G': [[0.], [0.], [0.], [1.]],
                'selection': {'screening': [{'prediction': {'metrics': {'score': 1000000.}}}]}}]
    history.append({'F': [[.5, 6.], [3., 5.]], 'G': [[0.], [0.]]})
    assert history_front(history) == [[.5, 6.], [3., 5.], [6., 2.]]


def test_optimizer_and_benchmark_share_requested_archive_preferences(outer_fixture, monkeypatch):
    from planner.plugins.outer.optimization import learned_selection
    data = outer_fixture
    data.intent.snapshot.config['learned_outer'].update(use_pareto_archive=True, objective_preferences={'score': 1.})
    seen = []
    original = learned_selection.screen_candidates
    def screen(*args, **kwargs):
        seen.append((deepcopy(kwargs['archive']), kwargs['preferences']))
        return original(*args, **kwargs)
    monkeypatch.setattr(learned_selection, 'screen_candidates', screen)
    result = data.optimize(generations=2)
    assert seen == [([[-10.]], [1.])]
    assert result['candidate_selector']['configuration']['use_pareto_archive'] is True
    assert data.evaluated == [0., 1., 2., 3., 4.]  # Repeated candidates hit cache.
    data.optimize(generations=2)
    assert len(seen) == 1  # Resume reuses exact selection and evaluations.


@pytest.mark.parametrize('matching', [False, True])
def test_public_archive_preferences_require_matching_production_benchmark(outer_protocol, monkeypatch, matching):
    from planner.plugins.outer.optimization.learned import outer_search_contract
    from planner.plugins.training.graph_transformer.evaluation import approval
    from tests.fixtures.benchmark import DEFINITIONS, admission_evidence, save_benchmark
    data = outer_protocol
    data.intent.snapshot.config['objectives'] = [dict(name=name, source='science', metric=name, **spec)
                                                for name, spec in DEFINITIONS.items()]
    definitions = objective_definitions(data.intent.snapshot)
    data.bundle.contract['regression_heads'] = ['objective:' + name for name in definitions]
    data.bundle.contract['head_label_sources'] = {'objective:' + name: {
        'trained': True, 'label_source': {'definition': spec}} for name, spec in definitions.items()}
    monkeypatch.setattr(inference, 'value_prediction', lambda *a, **kw: {
        'metrics': {'objective:cost': 2., 'objective:science': 3.}})
    request = data.request()
    request['n_proposals'] = 4
    observation = data.observation()
    observation.objectives = {'cost': 2., 'science': 3.}
    observation.objective_units = {'cost': 's', 'science': '1'}
    observation.science.metrics = observation.objectives
    observation.science.metric_units = observation.objective_units
    request['pareto_archive'] = [save_outer_observation(data.planner, data.intent, data.variables, [2.], observation)]
    request['objective_preferences'] = {'science': 1.}
    monkeypatch.setattr(approval, 'software_manifest', lambda **kw: {'code': 'fixture'})
    evidence = admission_evidence('l1', model_hash='a'*64)
    evidence['objective_definitions'] = objective_definitions(data.intent.snapshot)
    options = dict(request['instance']['configuration'])
    if matching: options.update(use_pareto_archive=True, objective_preferences={'science': 1.})
    evidence['configuration']['learned_outer'] = options
    evidence['configuration']['search_contract'] = outer_search_contract(options, data.variables,
        {'generations': 2, 'population': 4})
    data.entry.contract['training_dataset_id'] = 'dataset'
    benchmark = save_benchmark(data.planner, evidence)
    record = approval.checked_benchmarks(data.planner, data.entry, {'benchmark': benchmark})['roles']['l1']
    data.entry.set({'state': 'PRODUCTION', 'benchmark': {'schema': 'model-approvals-1.0', 'roles': {'l1': record}}})
    data.planner.project.set_item(data.entry.name, data.entry)
    result = infer_request(data.planner, request)
    assert result['fallback'] == {'used': not matching, 'reason': None if matching else '0938_PRODUCTION_SEARCH_NOT_BENCHMARKED'}
    assert bool(data.loads) is matching


def test_msb_rejects_other_intent_and_conflicting_argument_sources(outer_protocol):
    data = outer_protocol
    request = data.request()
    request['instance']['intent']['seed'] += 1
    with pytest.raises(Exception, match='INFERENCE_REQUEST_INVALID'):
        data.planner.propose(data.intent, request=request)
    with pytest.raises(Exception, match='INFERENCE_REQUEST_INVALID'):
        data.planner.propose(data.intent, request=data.request(), configuration={})
    assert not data.loads and not data.events
