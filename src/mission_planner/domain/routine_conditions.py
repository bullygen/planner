"""Предикаты процедур: явные источники состояния, единицы и дискретные отсчёты.

Общий код не моделирует физику. Сценарный twin предоставляет значения и время;
между его отсчётами значения не интерполируются и пересечения не угадываются.
"""

import ast
import math
from functools import lru_cache

from mission_planner.domain.expressions import FUNCTIONS, evaluate_expression
from mission_planner.errors import PlannerError
from mission_planner.physics.units import metric_converter, physical_unit

TIME_NAMES = {"start", "duration", "time", "elapsed"}


@lru_cache(maxsize=256)
def _unit(value):
    """Не разбирать заново неизменённую единицу на каждом отсчёте."""
    return physical_unit(value)


@lru_cache(maxsize=256)
def _names(source):
    """Кэш только синтаксиса, без состояния модели или результатов предиката."""
    if not isinstance(source, str) or not source or len(source) > 4096:
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Нужна формула длиной 1–4096 символов")
    try:
        return frozenset(node.id for node in ast.walk(ast.parse(source, mode="eval")) if isinstance(node, ast.Name)) - FUNCTIONS.keys()
    except SyntaxError as error:
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Некорректная формула условия процедуры") from error


def condition_spec(rule, *, sandbox=True):
    """Проверить декларацию до физического расчёта; неизвестное поле не получает ноль."""
    if hasattr(rule, "to_dict"):
        rule = rule.to_dict()
    if not isinstance(rule, dict) or not isinstance(rule.get("name"), str) or not rule["name"]:
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Условию нужны непустое имя и декларация ConstraintSpec")
    if not sandbox and rule.get("approval_state") != "released":
        raise PlannerError("CONSTRAINT_UNRELEASED", "Production требует утверждённые условия процедуры")
    expression = rule.get("expression", {})
    if rule.get("kind") != "hard" or expression.get("kind") != "formula":
        raise PlannerError("ROUTINE_CONDITION_UNSUPPORTED", "Условие процедуры должно быть hard formula")
    if set(expression) - {"kind", "source", "state_source", "state_fields", "state_selector"}:
        raise PlannerError("ROUTINE_CONDITION_UNSUPPORTED", "Неизвестные поля декларации условия")
    selector = expression.get("state_selector", {})
    if not isinstance(selector, dict) or any(not isinstance(key, str) or not key for key in selector):
        raise PlannerError("ROUTINE_CONDITION_INVALID", "state_selector должен быть словарём параметров источника")
    fields = expression.get("state_fields", {})
    if (not isinstance(fields, dict) or any(not isinstance(key, str) or not key.isidentifier()
            or key in TIME_NAMES or key in FUNCTIONS or not isinstance(value, str) or not value
            for key, value in fields.items())):
        raise PlannerError("ROUTINE_CONDITION_INVALID", "state_fields задаёт новые имена переменных и поля состояния")
    source = expression.get("state_source", "clock")
    if not isinstance(source, str) or not source or fields and source == "clock":
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Для физических полей нужен явный state_source")
    source_text = expression.get("source", "")
    if not isinstance(source_text, str):
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Формула должна быть строкой")
    names = _names(source_text)
    if names - TIME_NAMES - fields.keys():
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Неизвестная переменная в условии процедуры")
    units = rule.get("units", {})
    if not isinstance(units, dict):
        raise PlannerError("ROUTINE_CONDITION_INVALID", "units должен быть словарём по переменным")
    for name in names:
        value = units.get(name)
        if not isinstance(value, str):
            physical_unit(value)  # Устойчивая ошибка, до обращения к hash cache.
        _unit(value)
    return rule, expression, fields, names


@lru_cache(maxsize=256)
def _convert(source, target):
    """Ограниченный кэш преобразований, объявленных моделью и правилом."""
    return metric_converter(source, target, field="routine_condition")


def condition_value(rule, action, sample, *, sandbox=True):
    """Вычислить bool по одному фактическому отсчёту выбранного источника."""
    rule, expression, fields, names = condition_spec(rule, sandbox=sandbox)
    origin = getattr(action, 'parameters', {}).get('routine_clock_origin_s', 0.)
    if type(origin) not in (int, float) or not math.isfinite(origin):
        raise PlannerError('ROUTINE_CLOCK_INVALID', 'Начало отсчёта процедуры должно быть конечным числом секунд')
    clock = {"start": action.start_s - origin, "duration": action.duration_s,
             "time": sample["time_s"] - origin, "elapsed": sample["time_s"] - action.start_s}
    context = {}
    for name in names:
        if name in TIME_NAMES:
            value, source_unit = clock[name], "s"
        else:
            field = fields[name]
            if field not in sample["values"]:
                raise PlannerError("ROUTINE_STATE_UNAVAILABLE", "Нет требуемого поля состояния", field=field)
            value, source_unit = sample["values"][field], sample["units"].get(field)
        context[name] = _convert(source_unit, rule["units"][name])(value)
    result = evaluate_expression(expression["source"], context)
    if type(result) is not bool:
        raise PlannerError("ROUTINE_CONDITION_INVALID", "Условие процедуры должно возвращать bool")
    return result, context


def has_runtime_conditions(schedule):
    """Дешёвая проверка: обычные планы не запускают монитор процедур."""
    if getattr(schedule, "goals", None) is None:
        return False
    return any(getattr(goal, "parameters", {}).get("routine_abort_conditions") or any(
        rule.get("expression", {}).get("state_fields") for rule in getattr(goal, "parameters", {}).get("routine_preconditions", []))
        for goal in schedule.goals.get_items())


def first_termination(schedule, samples):
    """Самое раннее срабатывание по всем действиям, включая параллельные ресурсы.

samples(action, rule, entry_only) выдаёт упорядоченные отсчёты одного источника.
Предусловие должно иметь отсчёт точно на входе; abort проверяется на [start,end).
"""
    earliest = None
    goals = {goal.name: goal for goal in schedule.goals.get_items()}
    for action in sorted(schedule.actions, key=lambda item: (item.start_s, item.name)):
        if earliest is not None and action.start_s > earliest["time_s"]:
            break
        goal = goals[action.goal_id]
        for parameter, phase in (("routine_preconditions", "precondition"), ("routine_abort_conditions", "abort")):
            for rule in goal.parameters.get(parameter, []):
                condition_spec(rule, sandbox=schedule.scenario.sandbox)
                if phase == "precondition" and not rule.get("expression", {}).get("state_fields"):
                    continue  # Временные предусловия уже проверяет общий checker.
                found, previous = False, -float("inf")
                for sample in samples(action, rule, phase == "precondition"):
                    at_s = sample["time_s"]
                    if not action.start_s <= at_s < action.get_end_s() or at_s < previous:
                        raise PlannerError("ROUTINE_SAMPLE_INVALID", "Отсчёты должны идти по времени внутри действия")
                    if not found and at_s != action.start_s:
                        raise PlannerError("ROUTINE_STATE_UNAVAILABLE", "Нужен отсчёт состояния точно на входе процедуры", action=action.name)
                    found, previous = True, at_s
                    if earliest is not None and at_s > earliest["time_s"]:
                        break
                    value, context = condition_value(rule, action, sample, sandbox=schedule.scenario.sandbox)
                    if value == (phase == "abort"):
                        candidate = {"time_s": at_s, "action_id": action.name, "goal_id": action.goal_id,
                                     "phase": phase, "rule": rule["name"], "state_source": rule["expression"].get("state_source", "clock"),
                                     "resource_id": sample.get("resource_id"), "values": context, "units": dict(rule.get("units", {}))}
                        key = lambda value: (value["time_s"], value["action_id"], value["phase"], value["rule"], value["resource_id"] or "")
                        if earliest is None or key(candidate) < key(earliest):
                            earliest = candidate
                        break
                if not found:
                    raise PlannerError("ROUTINE_STATE_UNAVAILABLE", "Нет отсчётов для условия процедуры", action=action.name, rule=rule["name"])
    return earliest
