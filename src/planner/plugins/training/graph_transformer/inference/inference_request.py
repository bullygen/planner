"""Training §35: публичный JSON L2 и тот же путь через существующий MSB propose.

Все данные принимаются декларативно. Формат не вводит предметные MSB сущности,
не выбирает Python import и не подменяет полную проверку выбранным L3.
"""

from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.inference.request_contract import (
    model_entry, request_intent, validate_message, validator as validator,
)
from planner.storage.local_project_store import digest


def configuration(search, goal_count, prefix_count):
    """Публичный beam использует существующий decoder; квоты не округляются."""
    from planner.plugins.training.graph_transformer.inference.engine import inference_budget
    config = deepcopy(search)
    config['mode'] = 'neural_proposal_gds_repair'
    width = inference_budget(config, 'beam_width', maximum=256)
    top = inference_budget(config, 'top_k', maximum=256)
    steps = inference_budget(config, 'max_steps', max(1, goal_count - prefix_count + 1), maximum=100000)
    # Неявный предел равен верхней границе раскрытий заданного beam, включая EOS.
    config.setdefault('max_expansions', width * top * steps)
    for name, default, maximum in (('max_expansions', None, 100000), ('max_repairs', 1, 256), ('max_nodes', 20000, 100000)):
        inference_budget(config, name, default, maximum=maximum)
    config['max_steps'] = steps
    return config


def propose_request(planner, request, *, expected_intent=None):
    """Вернуть сохраняемый ScheduleCandidate; действия не дублируются в diagnostics."""
    validate_message(request, 'planner-inference-request-1.0')
    intent = request_intent(request['scenario'], request['valid_action_mask']['goal_ids'], expected_intent, mask=True)
    from planner.plugins.training.graph_transformer.inference.inference_context import prepare_context
    prepared, context = prepare_context(planner, intent, request)
    config = configuration(request['search'], len(context['graph']['goal_ids']), len(context['actions']))
    entry = model_entry(planner, request['model_id'])
    from planner.plugins.training.graph_transformer.environment.runtime import runtime_scheduler
    scheduler = runtime_scheduler(planner, prepared.scenario)
    if request['fallback']['engine'] != scheduler.spec.plugin_id:
        raise PlannerError('INFERENCE_FALLBACK_MISMATCH', 'fallback.engine должен совпасть с классическим solver адаптера',
                           declared=request['fallback']['engine'], actual=scheduler.spec.plugin_id)
    from planner.plugins.training.graph_transformer.inference.engine import infer_schedule
    result = infer_schedule(planner, entry, prepared, config, scheduler=scheduler, prefix_context=context,
                            fallback_policy=request['fallback'], return_prediction=True)
    stats = result.diagnostics.get('learned')
    if stats is None:
        raise PlannerError('INFERENCE_REQUEST_INVALID', 'Не удалось получить полный результат learned inference')
    from planner.domain.plans import schedule_hash
    response = {'schema_version': 'planner-inference-response-1.0', 'request_sha256': digest(request),
        'schedule_hash': schedule_hash(result),
        'model_id': request['model_id'], 'model_weights_sha256': entry.contract.get('weights_sha256'),
        'plan': [action.to_dict() for action in result.actions], 'status': result.status,
        'model_predictions': stats.get('final_prediction') or {},
        'search_statistics': {key: value for key, value in stats.items() if key not in ('final_prediction', 'ood', 'predictions')},
        'ood': {'score': None, **stats['ood']}, 'repair': {'used': stats['repair_calls'] > 0, 'engine': scheduler.spec.plugin_id},
        'final_validation_required': True}
    validate_message(response, 'planner-inference-response-1.0')
    del response['plan']
    result.diagnostics['inference_response_metadata'] = response
    result.provenance['inference_request_sha256'] = response['request_sha256']
    return result


def inference_response(result):
    """Собрать JSON ответа из одного сохранённого плана; не выдавать устаревшие predictions."""
    from planner.domain.plans import schedule_hash
    metadata = result.diagnostics.get('inference_response_metadata', {})
    if metadata.get('schedule_hash') != schedule_hash(result):
        raise PlannerError('INFERENCE_RESPONSE_STALE', 'План изменён или не имеет ответа публичного inference')
    response = {**deepcopy(metadata), 'plan': [action.to_dict() for action in result.actions]}
    return validate_message(response, 'planner-inference-response-1.0')


def infer_request(planner, request):
    """Публичный Python вход с входом и выходом JSON; для сохранения используйте MSB propose."""
    if isinstance(request, dict) and request.get('schema_version') == 'outer-planner-inference-1.0':
        from planner.plugins.training.graph_transformer.inference.outer_request import (
            infer_outer_request,
        )
        return infer_outer_request(planner, request)
    return inference_response(propose_request(planner, request))
