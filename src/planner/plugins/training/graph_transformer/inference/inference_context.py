"""Training §35: неизменный prefix, явные decoder features и внешняя action mask.

Состояние здесь задаёт вход нейросети. Физические начальные условия находятся
в полном intent; окончательное исполнение всё равно проверяет выбранный L3.
"""

import math
from copy import deepcopy

from planner.domain import Action
from planner.errors import PlannerError
from planner.ports.schema import finite_number
from planner.plugins.training.graph_transformer.environment.masks import hard_mask
from planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    STATE_FEATURES,
    build_graph,
    prefix_state,
)
from planner.storage.local_project_store import digest


def request_error(message):
    raise PlannerError('INFERENCE_REQUEST_INVALID', message)


def prepare_prefix(intent, partial_plan):
    """Зафиксировать весь переданный prefix; не менять вход и ранее заданные locks."""
    result = intent.clone()
    from planner.domain.block_decisions import prepare_block_candidate
    result, rejected = prepare_block_candidate(result)
    if rejected is not None:
        request_error('Исходные размещения блоков не допускают продолжения')
    actions = [Action.from_dict(value) for value in partial_plan]
    ids = {goal.name for goal in result.goals.get_items()}
    if (len({action.name for action in actions}) != len(actions)
            or len({action.goal_id for action in actions}) != len(actions)
            or any(action.goal_id not in ids for action in actions)
            or actions != sorted(actions, key=lambda action: (action.start_s, action.name))):
        request_error('partial_plan требует упорядоченные уникальные действия известных целей')
    for action in actions:
        if (not math.isfinite(action.start_s) or not math.isfinite(action.duration_s)
                or action.start_s < 0 or action.duration_s <= 0 or action.get_end_s() > result.scenario.horizon_s):
            request_error('Действие prefix должно целиком лежать внутри горизонта')
    fixed = {value['goal_id']: value for value in result.scenario.config.get('locked_actions', [])}
    for action in actions:
        if action.goal_id in fixed and Action.from_dict(fixed[action.goal_id]).to_dict() != action.to_dict():
            request_error('partial_plan противоречит существующему locked action')
        fixed[action.goal_id] = action.to_dict()
    result.scenario.config['locked_actions'] = list(fixed.values())
    # Исходное приближение не может подменить переданный prefix.
    result.initial_schedule = None
    identity = digest({'intent': intent.to_dict(), 'goal_order': [goal.name for goal in intent.goals.get_items()],
                       'partial_plan': [action.to_dict() for action in actions]})
    return result, actions, identity


def state_features(intent, actions, current_state, identity, *, plugins, initial=None):
    """Проверить schema, время, долю выбранного и числовые missing flags до tensors."""
    if current_state['schema_version'] != FEATURE_SCHEMA or current_state['context_sha256'] != identity:
        request_error('Состояние относится к другой feature schema или задаче/prefix')
    features = current_state['features']
    if set(features) != set(STATE_FEATURES):
        request_error('current_state должен явно содержать все decoder features, неизвестные — null')
    if any(value is not None and not finite_number(value) for value in features.values()):
        request_error('Decoder features должны быть конечными числами или null')
    if initial is None:
        initial = prefix_state(intent, actions, plugins=plugins)
    earliest = max(initial[2 * STATE_FEATURES.index('elapsed_s')], intent.scenario.config.get('past_until_s', 0.))
    time = features['elapsed_s']
    if (time is None or not earliest <= time <= intent.scenario.horizon_s
            or features['remaining_s'] != intent.scenario.horizon_s - time
            or features['selected_fraction'] != len(actions) / max(1, len(intent.goals.get_items()))):
        request_error('Время, remaining_s или selected_fraction противоречат prefix/горизонту')
    intent.scenario.config['past_until_s'] = max(intent.scenario.config.get('past_until_s', 0.), float(time))
    return [number for key in STATE_FEATURES for number in
            ((0., 0.) if features[key] is None else (float(features[key]), 1.))]


def prepare_context(planner, intent, request):
    """Внешняя mask сверяется до загрузки модели; её нельзя расширить прогнозом."""
    plugins = planner.registry.application_plugins()
    prepared, actions, identity = prepare_prefix(intent, request['partial_plan'])
    state = state_features(prepared, actions, request['current_state'], identity, plugins=plugins)
    prefix_ids = {action.goal_id for action in actions}
    if any(value['start_s'] < prepared.scenario.config['past_until_s'] and value['goal_id'] not in prefix_ids
           for value in prepared.scenario.config['locked_actions']):
        request_error('partial_plan должен содержать все зафиксированные действия до current_state')
    if len(prepared.goals.get_items()) > request['search'].get('max_nodes', 20000):
        raise PlannerError('INFERENCE_BUDGET', 'Уже число целей превышает max_nodes до построения graph')
    graph = build_graph(prepared, plugins=plugins)
    if len(graph['node_features']) > request['search'].get('max_nodes', 20000):
        raise PlannerError('INFERENCE_BUDGET', 'Размер graph превышает max_nodes до загрузки модели')
    mask = request['valid_action_mask']
    actual = hard_mask(prepared, actions, plugins=plugins)
    if (mask['context_sha256'] != identity or mask['goal_ids'] != graph['goal_ids']
            or mask['allowed'] != actual['mask']):
        request_error('valid_action_mask устарела или расходится с внешним checker')
    return prepared, {'actions': actions, 'state': state, 'mask': actual, 'graph': graph,
                      'context_sha256': identity}


def make_context(planner, intent, partial_plan=(), *, features=None):
    """Получить JSON состояния/маски без весов, solver, L3; неизвестная физика — null.

    Явные features могут содержать полученные извне значения. Они не становятся
    физическим checkpoint и не отменяют повторную L3 проверку исполнения.
    """
    plugins = planner.registry.application_plugins()
    serialized = [value.to_dict() if isinstance(value, Action) else deepcopy(value) for value in partial_plan]
    prepared, actions, identity = prepare_prefix(intent, serialized)
    values = prefix_state(prepared, actions, plugins=plugins)
    if features is None:
        features = {key: values[2 * i] if values[2 * i + 1] else None for i, key in enumerate(STATE_FEATURES)}
        elapsed = max(features['elapsed_s'], prepared.scenario.config.get('past_until_s', 0.))
        if elapsed > features['elapsed_s']:
            features = dict.fromkeys(STATE_FEATURES)
            features.update(elapsed_s=elapsed, remaining_s=prepared.scenario.horizon_s - elapsed,
                            selected_fraction=len(actions) / max(1, len(prepared.goals.get_items())))
    state = {'schema_version': FEATURE_SCHEMA, 'context_sha256': identity, 'features': deepcopy(features)}
    state_features(prepared, actions, state, identity, plugins=plugins, initial=values)
    graph = build_graph(prepared, plugins=plugins)
    mask = hard_mask(prepared, actions, plugins=plugins)
    return {'partial_plan': serialized, 'current_state': state, 'valid_action_mask': {
        'schema_version': 'planner-action-mask-1.0', 'context_sha256': identity,
        'goal_ids': graph['goal_ids'], 'allowed': list(mask['mask'])}}


def verify_prefix(result, context):
    """Даже неисправный внешний repair/fallback не может переписать уже заданные действия."""
    actual = {action.name: action.to_dict() for action in result.actions}
    expected = {action.name: action.to_dict() for action in context['actions']}
    for name in expected.keys() & actual.keys():
        # Solver может явно отметить уже зафиксированное действие locked=true.
        if actual[name].get('locked') is True:
            actual[name]['locked'] = expected[name].get('locked')
    until = context['state'][2 * STATE_FEATURES.index('elapsed_s')]
    if (len(actual) != len(result.actions) or any(actual.get(name) != action for name, action in expected.items())
            or any(action.start_s < until and action.name not in expected for action in result.actions)):
        raise PlannerError('INFERENCE_PREFIX_CHANGED', 'Solver изменил или потерял действие partial_plan')
