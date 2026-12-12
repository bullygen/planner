"""Проверенные исполнения участников общего опыта для совместного L4.

Модели читаются по одной. Телеметрия всего ансамбля не собирается скрыто
в ещё одну большую копию; пользовательский L4 выбирает нужные ряды и маски.
"""
from copy import deepcopy

from planner.domain import TwinRunResult
from planner.domain.simulation.dynamics import checked_twin_result
from planner.domain.plans import schedule_hash
from planner.domain.simulation.science import science_identity
from planner.errors import PlannerError
from planner.plugins.experiment.system_runtime import (
    SYSTEM_SCENARIO, model_programs, project_schedule, validate_system_goals,
)
from planner.ports.runtime_budget import check_budget


def iter_system_executions(planner, execution, *, input_refs=None):
    """Выдать (имя входа, TwinRunResult, mapping общих целей в нативные).

    По умолчанию требуются все участники. input_refs позволяет явно выбрать
    необходимые модели, сохраняя проверку их принадлежности общему расписанию.
    Пропавшее или изменённое исполнение вызывает ошибку, а не пустую телеметрию.
    Неуспешный L3 сохраняет success/feedback; пригодность научных отсчётов и
    доставка проверяются обработчиком. Итератор не запускает модели.
    """
    common = planner.materialize(execution)
    if not isinstance(common,TwinRunResult) or common.schedule.scenario.scenario != SYSTEM_SCENARIO:
        raise PlannerError('SYSTEM_SCIENCE_CONTEXT', 'Нужно сохранённое исполнение общей программы')
    validate_system_goals(common.schedule.scenario,common.schedule.goals)
    programs = model_programs(common.schedule.scenario)
    selected = list(programs) if input_refs is None else input_refs
    if (not isinstance(selected,(list,tuple)) or not selected
            or any(not isinstance(name,str) or name not in programs for name in selected)
            or len(selected) != len(set(selected))):
        raise PlannerError('SYSTEM_SCIENCE_INPUTS', 'Выберите разные входы из этой общей программы')
    receipts = common.provenance.get('model_results')
    if not isinstance(receipts,dict) or set(receipts) - set(programs):
        raise PlannerError('SYSTEM_SCIENCE_CONTEXT', 'Ссылки исполнений не соответствуют составу программы')
    for name in selected:
        receipt = receipts.get(name)
        if (not isinstance(receipt,dict)
                or any(not isinstance(receipt.get(key),str) or not receipt[key]
                       for key in ('name','schedule_hash','result_hash'))):
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING',
                'Нет сохранённого исполнения с подтверждением содержимого; требуется новый L3', input_ref=name)
    for name in selected:
        check_budget()
        native,mapping = programs[name]
        projected,_ = project_schedule(common.schedule,native,mapping)
        controls = common.provenance.get("model_controls", {}).get(name)
        if controls:
            from planner.domain import Action
            from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import goal_for_transition
            for record in controls:
                control = Action.from_dict(record)
                projected.actions.append(control)
                projected.goals.add(goal_for_transition(control))
            projected.actions.sort(key=lambda action: (action.start_s, action.name))
        expected = schedule_hash(projected)
        receipt = receipts[name]
        if receipt['schedule_hash'] != expected:
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISMATCH', 'Ссылка относится к другой программе участника', input_ref=name)
        result = recorded_system_execution(planner, name, receipt, projected=projected)
        yield name,result.clone(),deepcopy(mapping)


def recorded_system_execution(planner, name, receipt, *, projected=None):
    """Read the exact saved native execution, including inputs resolved during the common L3."""
    key = receipt.get('name') if isinstance(receipt, dict) else None
    if not key:
        raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING', 'Не сохранена ссылка на исполнение', input_ref=name)
    try:
        stored = planner.project.get_item(key)
    except KeyError:
        stored = None
    if not isinstance(stored, TwinRunResult):
        raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING', 'Сохранённое исполнение отсутствует в проекте', input_ref=name)
    result = planner.materialize(stored)
    checked_twin_result(result, projected if projected is not None else result.schedule, expected_hash=receipt.get('schedule_hash'))
    if science_identity(result) != receipt.get('result_hash'):
        raise PlannerError('SYSTEM_SCIENCE_EXECUTION_CHANGED', 'Содержимое исполнения изменилось после общего L3', input_ref=name)
    return result
