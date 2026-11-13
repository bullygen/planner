"""Проверенные исполнения участников общего опыта для совместного L4.

Модели читаются по одной. Телеметрия всего ансамбля не собирается скрыто
в ещё одну большую копию; пользовательский L4 выбирает нужные ряды и маски.
"""
from copy import deepcopy

from mission_planner.domain import TwinRunResult
from mission_planner.domain.dynamics import checked_twin_result
from mission_planner.domain.plans import schedule_hash
from mission_planner.domain.science import science_identity
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_runtime import (
    SYSTEM_SCENARIO, model_programs, project_schedule, validate_system_goals,
)
from mission_planner.ports.runtime_budget import check_budget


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
        expected = schedule_hash(projected)
        receipt = receipts[name]
        if receipt['schedule_hash'] != expected:
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISMATCH', 'Ссылка относится к другой программе участника', input_ref=name)
        try:
            result = planner.materialize(planner.project.get_item(receipt['name']))
        except KeyError as error:
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING', 'Сохранённое исполнение отсутствует в проекте', input_ref=name) from error
        if result is None:
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING', 'Сохранённое исполнение отсутствует в проекте', input_ref=name)
        checked_twin_result(result,projected,expected_hash=expected)
        if science_identity(result) != receipt['result_hash']:
            raise PlannerError('SYSTEM_SCIENCE_EXECUTION_CHANGED', 'Содержимое исполнения изменилось после общего L3', input_ref=name)
        yield name,result.clone(),deepcopy(mapping)
