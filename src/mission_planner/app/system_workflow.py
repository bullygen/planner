"""Сохранённая обработка результата общего опыта через обычный MSB pipeline."""

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import json

from mission_planner.domain import DOMAIN_TYPES, PipelineDefinition
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


def _arguments(step):
    """Те же правила MSB: прямые параметры перекрывают вложенные attributes."""
    nested = step.get('attributes', {})
    if not isinstance(nested, dict):
        raise PlannerError('SYSTEM_WORKFLOW_INVALID', 'attributes должен быть объектом')
    return {**nested, **{key:value for key,value in step.items()
                        if key not in ('operation','obj','after','method','attributes')}}


def validate_workflow(planner, definition, *, scenario=None):
    """Проверить ссылки и рабочую очередь до исполнения моделей.

    @execution — готовый PlanEvaluation. Последующая обработка не меняет
    постановку опыта; для обучения используется самостоятельная очередь trainer.
    Порядок исполнения и разрешение ссылок выполняет MSB.
    """
    if not isinstance(definition, PipelineDefinition) or not definition.steps:
        raise PlannerError('SYSTEM_WORKFLOW_INVALID', 'Нужна непустая PipelineDefinition')
    steps = definition.steps
    if (not isinstance(steps, dict) or 'execution' in steps
            or any(not isinstance(name, str) or not name.strip() or not isinstance(step, dict) for name, step in steps.items())):
        raise PlannerError('SYSTEM_WORKFLOW_INVALID', 'Шаги должны быть именованными; execution зарезервирован')
    try:
        json.dumps(steps, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError('SYSTEM_WORKFLOW_INVALID', 'Шаги должны содержать конечные JSON-данные') from error
    graph = {'execution': set()}
    for name, step in steps.items():
        if step.get('operation') not in ('inspect', 'synthesize', 'infer', 'run_task'):
            raise PlannerError('SYSTEM_WORKFLOW_OPERATION', 'Обработка результата использует inspect, synthesize, infer или run_task', step=name)
        target = step.get('obj')
        if not isinstance(target, str) or not target.startswith('@') or target[1:] not in {'execution', *steps}:
            raise PlannerError('SYSTEM_WORKFLOW_REFERENCE', 'Вход шага должен ссылаться на @execution или другой шаг', step=name)
        after = step.get('after', [])
        if isinstance(after, str):
            after = [after]
        if not isinstance(after, list) or any(not isinstance(key, str) or key not in {'execution', *steps} for key in after):
            raise PlannerError('SYSTEM_WORKFLOW_REFERENCE', 'Неверная ссылка after', step=name)
        graph[name] = {target[1:], *after}
        if step['operation'] == 'run_task':
            arguments = _arguments(step)
            task = planner.registry.task(arguments.get('task'))
            if task.EXECUTION_KIND != 'worker':
                raise PlannerError('SYSTEM_WORKFLOW_QUEUE', 'Этот шаг требует отдельной очереди обучения', step=name)
            validate = getattr(task, 'validate_for_scenario', None)
            if scenario is not None and target == '@execution' and callable(validate):
                validate(planner.registry, scenario, {key:value for key,value in arguments.items() if key != 'task'})
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise PlannerError('SYSTEM_WORKFLOW_CYCLE', 'В последовательности есть цикл зависимостей') from error


def snapshot_workflow(planner, system):
    """Закрепить определение вместе с физическими входами, сохранив старые версии."""
    name = system.get('workflow_ref')
    if not name:
        return None
    items = {item.name: item for item in planner.project.get_items()}
    if name not in items:
        raise PlannerError('SYSTEM_WORKFLOW_MISSING', 'Сохранённая последовательность отсутствует', name=name)
    definition = planner.materialize(items[name])
    validate_workflow(planner, definition)
    snapshot = definition.to_dict()
    return {'snapshot': snapshot, 'hash': digest(snapshot)}


def read_workflow(planner, bound):
    """Прочитать именно закреплённые шаги, а не текущий одноимённый объект."""
    name, value = bound['system'].get('workflow_ref'), bound.get('workflow')
    if not name and value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {'snapshot', 'hash'}
            or value['hash'] != digest(value['snapshot']) or value['snapshot'].get('name') != name
            or value['snapshot'].get('type') != 'PipelineDefinition'):
        raise PlannerError('SYSTEM_WORKFLOW_CHANGED', 'Нет неизменённой закреплённой последовательности')
    definition = PipelineDefinition.from_dict(deepcopy(value['snapshot']))
    validate_workflow(planner, definition)
    return definition


def process_result(planner, bound_product, evaluation):
    """Обработать сохранённое исполнение; сохранить оценки L1 и ссылки на результаты."""
    from mission_planner.app.results import keep_result
    from mission_planner.plugins.experiment.system_bindings import read_bound_system
    bound = read_bound_system(planner.materialize(bound_product), require_complete=True)
    definition = read_workflow(planner, bound)
    if definition is None:
        return evaluation
    stamp = {'definition': definition.name, 'definition_hash': bound['workflow']['hash'],
             'input_evaluation': evaluation.name, 'outputs': {}, 'status': 'NOT_RUN'}
    if evaluation.twin is None:
        stamp['reason'] = 'execution_unavailable'
    else:
        steps = {'execution': {'operation': 'inspect', 'obj': None, 'get_item': {'name': evaluation.name}},
                 **deepcopy(definition.steps)}
        run = planner.pipeline(steps)
        if run.failed:
            raise PlannerError('SYSTEM_WORKFLOW_FAILED', 'Последующая обработка не завершена', steps=run.failed)
        for name in definition.steps:
            output = run.of(name)
            if not isinstance(output, tuple(DOMAIN_TYPES)):
                # Просмотр промежуточного поля может вернуть обычный JSON.
                from mission_planner.domain import DataProduct
                output = keep_result(planner, DataProduct(name='workflow-' + name,
                    format_id='workflow-value-1.0', data={'value': output}), namespace='system_workflow')
            elif not any(item.name == output.name and item.fingerprint() == output.fingerprint()
                         for item in planner.project.get_items()):
                output = keep_result(planner, output, namespace='system_workflow')
            stamp['outputs'][name] = {'name': output.name, 'type': type(output).__name__,
                                     'placeholder': output.provenance.get('workflow_placeholder') is True}
            titles = definition.provenance.get('step_titles', {})
            title = titles.get(name) if isinstance(titles, dict) else None
            if isinstance(title, str) and title.strip():
                stamp['outputs'][name]['title'] = title
        stamp['status'] = 'COMPLETE'
    result = evaluation.clone()
    result.name = 'processed-evaluation'
    result.provenance['system_workflow'] = stamp
    return keep_result(planner, result, namespace='system_workflow')
