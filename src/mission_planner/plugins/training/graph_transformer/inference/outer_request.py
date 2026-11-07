"""Training §36: public L1 value/ranking request поверх штатного selector.

Population — предложения внешнего optimizer (его ask). Ответ ещё нельзя tell
как истинные objectives: нужны обычные L2 и выбранные L3/L4.
"""

import math
from copy import deepcopy
from itertools import chain

from mission_planner.domain import ArtifactRef, DataProduct, ExperimentIntent, Goals
from mission_planner.domain.objectives import objective_units
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import publish_json, read_json
from mission_planner.plugins.training.graph_transformer.inference.inference_request import (
    model_entry,
    validate_message,
)
from mission_planner.storage.local_project_store import digest


def validate_vector(vector, variables):
    """Нет clipping/округления; значения должны уже удовлетворять decision contract."""
    if len(vector) != len(variables):
        raise PlannerError('DECISION_INVALID', 'Размер вектора не соответствует variables')
    for value, spec in zip(vector, variables):
        low, high = spec['bounds']
        try:
            valid = (type(value) in (int, float) and math.isfinite(value) and low <= value <= high
                     and (spec.get('type', 'float') != 'int' or value == int(value)))
        except (OverflowError, ValueError):
            valid = False
        if not valid:
            raise PlannerError('DECISION_INVALID', 'Вектор вне bounds либо требует неявного округления')


def infer_outer_request(planner, request, *, expected_intent=None):
    """Полный JSON запрос; история, квоты и контракт проверяются до весов/teacher."""
    validate_message(request, 'outer-planner-inference-1.0')
    source = request['instance']
    intent = ExperimentIntent.from_dict(source['intent'])
    goals = intent.goals.to_dict()
    if set(source['goal_order']) != set(goals['items']):
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'goal_order не соответствует исходным целям')
    goals['items'] = {name: goals['items'][name] for name in source['goal_order']}
    intent.goals = Goals.from_dict(goals)
    if expected_intent is not None and intent.to_dict() != expected_intent.to_dict():
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'instance.intent не соответствует MSB объекту propose')
    variables, limits, configuration = source['variables'], source['budgets'], source['configuration']
    population, count = request['population'], request['n_proposals']
    if (len(population) > limits['max_candidates'] or len(request['pareto_archive']) > limits['max_archive_points']
            or count > len(population) or len(intent.goals.get_items()) > limits['max_nodes']):
        raise PlannerError('INFERENCE_BUDGET', 'Population/archive/n_proposals/graph превышают явный бюджет')
    if (any(type(limits[key]) is not int for key in limits) or type(count) is not int
            or any(type(source[key]) is not int for key in ('generation', 'generation_budget'))):
        raise PlannerError('INFERENCE_BUDGET', 'Квоты и generation должны быть целыми, без boolean или округления')
    from mission_planner.plugins.outer.optimization.learned import (
        outer_search_contract,
        validate_learned_configuration,
    )
    validate_learned_configuration(configuration)
    if len(population) > count * configuration['offspring_multiplier']:
        raise PlannerError('INFERENCE_BUDGET', 'Population превышает заявленный offspring_multiplier')
    if source['generation'] >= source['generation_budget']:
        raise PlannerError('INFERENCE_BUDGET', 'generation находится за пределами generation_budget')
    units = objective_units(intent.scenario)
    specs = intent.scenario.config['objectives']
    if not specs:
        raise PlannerError('OBJECTIVE_INVALID', 'Нужна хотя бы одна явная цель L1')
    for spec in variables:
        if spec['kind'] in ('preferred_start', 'duration') and spec.get('goal_id') not in goals['items']:
            raise PlannerError('DECISION_INVALID', 'Переменная должна ссылаться на существующую цель')
    for row in chain(population, request['pareto_archive']):
        validate_vector(row['decision_vector'], variables)
    if len({tuple(row['decision_vector']) for row in population}) != len(population):
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'Population содержит повторные decision vectors')
    from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
    codec = DecisionCodec(intent, variables)
    from mission_planner.plugins.training.graph_transformer.inference.outer_observations import read_archive
    archive, origins = read_archive(planner, intent, variables, codec, request['pareto_archive'])
    preferences = request['objective_preferences']
    from mission_planner.plugins.outer.optimization.learned_selection import preference_vector
    weights = preference_vector(preferences, specs)
    effective_configuration = dict(configuration)
    if archive:
        if configuration.get('use_pareto_archive') is False:
            raise PlannerError('INFERENCE_REQUEST_INVALID', 'Непустой pareto_archive нельзя явно отключить')
        effective_configuration['use_pareto_archive'] = True
    if preferences is not None:
        effective_configuration['objective_preferences'] = preferences
    entry = model_entry(planner, request['model_id'])
    if entry.state in ('REJECTED', 'RETIRED'):
        raise PlannerError('MODEL_NOT_APPROVED', 'Модель отозвана')
    reason = None
    if any(spec['kind'] not in ('preferred_start', 'duration') for spec in variables):
        reason = 'DECISION_FEATURE_NOT_SUPPORTED'
    if not intent.scenario.sandbox or entry.state == 'PRODUCTION':
        from mission_planner.plugins.training.graph_transformer.evaluation.approval import (
            objective_definitions,
            production_approval,
        )
        search = outer_search_contract(effective_configuration, variables, {'mode': 'pareto',
            'generations': source['generation_budget'], 'population': count})
        reason = reason or production_approval(planner, entry, 'l1', search, definitions=objective_definitions(intent.scenario))
    bundle = None
    if reason is None:
        from mission_planner.plugins.training.graph_transformer.inference.engine import (
            ModelBundle,
            model_call,
        )
        try:
            bundle = model_call(ModelBundle, planner, entry, max_parameters=limits['max_parameters'], max_weight_bytes=limits['max_weight_bytes'])
        except PlannerError as error:
            if not error.code.startswith('MODEL_'):
                raise
            reason = error.code
    if bundle is not None:
        if 'simulator_value_training' not in bundle.contract['trained_stages']:
            reason = 'L1_VALUE_HEAD_NOT_TRAINED'
        from mission_planner.plugins.training.graph_transformer.evaluation.approval import (
            objective_definitions,
        )
        definitions = objective_definitions(intent.scenario)
        for spec in specs:
            head = bundle.contract.get('head_label_sources', {}).get('objective:' + spec['name'], {})
            if not head.get('trained'):
                reason = reason or 'L1_OBJECTIVE_HEAD_NOT_TRAINED'
            elif head.get('label_source', {}).get('definition') != definitions[spec['name']]:
                reason = reason or 'L1_OBJECTIVE_SOURCE_MISMATCH'
    details = {'screening': [], 'generation': source['generation']}
    selected = None
    if reason is None:
        from mission_planner.plugins.outer.optimization.learned_selection import screen_candidates
        candidates = (codec.decode(row['decision_vector']) for row in population)
        selected, details = screen_candidates(planner, bundle, candidates, count, total=len(population),
            seed=intent.seed, generation=source['generation'], configuration={**configuration, 'max_nodes': limits['max_nodes']},
            objective_specs=specs, archive=archive, preferences=weights)
        reason = details.get('fallback_reason')
    if selected is None:
        bundle = None
        selected = list(range(count))  # Тот же порядок classical ask, что при отключении selector в OuterOptimizer.
    screening = {row['index']: row for row in details['screening']}
    proposals = []
    for index in selected:
        row = screening.get(index, {})
        prediction = row.get('prediction') if reason is None else None
        proposals.append({'population_index': index, 'decision_vector': deepcopy(population[index]['decision_vector']),
            'predicted_objectives': None if prediction is None else {spec['name']: prediction['metrics']['objective:' + spec['name']] for spec in specs},
            'predicted_structural_feasibility': None if prediction is None else prediction.get('p_structural_feasible'),
            'predicted_simulation_success': None if prediction is None else prediction.get('p_simulation_success'),
            'structural_feasible': row.get('structural_feasible'), 'final_validation_required': True})
    response = {'schema_version': 'outer-planner-inference-response-1.0', 'request_sha256': digest(request),
        'model_id': request['model_id'], 'model_weights_sha256': entry.contract.get('weights_sha256'),
        'role': 'value_ranking', 'proposals': proposals, 'objective_units': units, 'observed_archive': origins,
        'search_statistics': details, 'fallback': {'used': reason is not None, 'reason': reason},
        'predictions_are_physical_labels': False, 'final_validation_required': True}
    return validate_message(response, 'outer-planner-inference-response-1.0')


def propose_outer_request(planner, request, *, expected_intent=None):
    """Тот же MSB propose сохраняет DataProduct со ссылками, не копии тяжёлых inputs."""
    response = infer_outer_request(planner, request, expected_intent=expected_intent)
    refs = {'request': publish_json(planner, 'outer-inference-request', request),
            'response': publish_json(planner, 'outer-inference-response', response)}
    # Вложенные archive CAS должны сохраняться при export/import проекта.
    refs.update({f'archive-{index}': ArtifactRef.from_dict(row['evaluation_ref'])
                 for index, row in enumerate(request['pareto_archive'])})
    return DataProduct(name='outer-proposals', format_id=response['schema_version'],
        data={'request_sha256': response['request_sha256'], 'proposal_count': len(response['proposals']),
              'final_validation_required': True}, artifacts=refs)


def outer_response(planner, product):
    """Прочитать точный сохранённый JSON; повреждённый CAS не считается ответом."""
    if not isinstance(product, DataProduct) or product.format_id != 'outer-planner-inference-response-1.0':
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'Нужен результат публичного L1 propose')
    response = validate_message(read_json(planner, product.artifacts['response']), product.format_id)
    request = validate_message(read_json(planner, product.artifacts['request']), 'outer-planner-inference-1.0')
    if (response['request_sha256'] != digest(request) or response['request_sha256'] != product.data['request_sha256']
            or len(response['proposals']) != product.data['proposal_count']):
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'Сохранённый ответ относится к другому запросу')
    return response
