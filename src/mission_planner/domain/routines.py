"""Общие hard guards процедур L2, одинаковые для GDS, ручного и learned плана."""

from copy import deepcopy
import math
from types import SimpleNamespace

from mission_planner.domain.models import RoutineDefinition
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


def routine_execution_context(scenario):
    """Выбранные исполнители L3/L4; смена поискового алгоритма L1/L2 допустима."""
    return {"scenario": scenario.scenario, "twin": scenario.profile.twin,
            "observation": scenario.profile.observation}


def routine_host_profile_hash(scenario):
    """Исполнительный профиль составного плана; алгоритмы поиска не закрепляются."""
    profile = scenario.profile.to_dict()  # Вложенные tagged profiles после MSB clone — Entity.
    return digest({key: profile[key] for key in ('twin', 'observation', 'config')})


def _definition_payload(value):
    """MSB восстанавливает вложенный tagged JSON как Entity после clone/from_dict."""
    return value.to_dict() if isinstance(value, RoutineDefinition) else value


def _bound_definition(goal, definitions):
    """Точная версия определения и её предусловий; отсутствие записи не есть default."""
    binding = goal.provenance.get("routine")
    if binding is None:
        return None
    if not isinstance(binding, dict) or not isinstance(definitions, dict):
        raise PlannerError("ROUTINE_RECOMPILE_REQUIRED", "Некорректная привязка процедуры", goal=goal.name)
    reference = binding.get("definition")
    definition = _definition_payload(definitions.get(reference)) if isinstance(reference, str) else None
    if (not isinstance(definition, dict) or digest(definition) != binding.get("definition_hash")
            or digest(goal.parameters.get("routine_preconditions", [])) != binding.get("preconditions_hash")
            or digest(goal.parameters.get("routine_abort_conditions", [])) != binding.get("abort_conditions_hash")):
        raise PlannerError("ROUTINE_RECOMPILE_REQUIRED", "Определение или условия процедуры изменены: создайте цель заново", goal=goal.name)
    return reference, definition


def routine_definitions_for(goals, definitions):
    """Сохранить только определения, на которые ссылаются выбранные цели."""
    selected = {}
    for goal in goals:
        bound = _bound_definition(goal, definitions)
        if bound is not None:
            reference, definition = bound
            selected[reference] = definition
    return deepcopy(selected)


def _add_definitions(result, additions):
    """Собрать ссылки без копирования всего словаря при обходе каждого узла."""
    if not isinstance(additions, dict):
        raise PlannerError("ROUTINE_DEFINITION_INVALID", "Определения процедур должны быть словарём по имени")
    for name, definition in additions.items():
        definition = _definition_payload(definition)
        if not isinstance(definition, dict) or definition.get("name") != name:
            raise PlannerError("ROUTINE_DEFINITION_INVALID", "Нужно определение процедуры с совпадающим именем", routine=name)
        if name in result and digest(result[name]) != digest(definition):
            raise PlannerError("ROUTINE_VERSION_CONFLICT", "В блоке и сценарии разные версии одноимённой процедуры", routine=name)
        result[name] = definition


def merge_routine_definitions(existing, additions):
    """Совпавшие версии объединяются; чужое одноимённое определение не затирается."""
    result = {}
    _add_definitions(result, existing)
    _add_definitions(result, additions)
    result = deepcopy(result)
    return result


def block_routine_definitions(node):
    """Замкнуть ссылки целей уже проверенного дерева, включая вложенные блоки."""
    definitions, goals, pending = {}, [], [node]
    while pending:
        current = pending.pop()
        _add_definitions(definitions, current.routine_definitions)
        if current.goals is not None:
            goals.extend(current.goals.get_items())
        pending.extend(current.children)
    return routine_definitions_for(goals, definitions)


def require_same_routine(source_goal, target_goal):
    """Явное сопоставление целей не может удалить или заменить процедуру блока."""
    source = source_goal.provenance.get("routine") if source_goal is not None else None
    target = target_goal.provenance.get("routine")
    if source != target or (source is not None and
            any(source_goal.parameters.get(field, []) != target_goal.parameters.get(field, [])
                for field in ("routine_preconditions", "routine_abort_conditions"))):
        raise PlannerError("BLOCK_ROUTINE_MISMATCH", "Для сопоставления нужны цели с одинаковой процедурой и предусловиями", goal=target_goal.name)


def validate_routine_bindings(intent):
    """Изменённые определение, условия или исполнитель требуют новой компиляции."""
    definitions = intent.scenario.config.get("routine_definitions", {})
    for goal in intent.goals.get_items():
        if _bound_definition(goal, definitions) is None:
            continue
        if goal.provenance["routine"].get("execution_context") != routine_execution_context(intent.scenario):
            raise PlannerError("ROUTINE_RECOMPILE_REQUIRED", "Изменены сценарий или исполнители процедуры", goal=goal.name)
        binding = goal.provenance['routine']
        if ('host_profile_hash' in binding and binding['host_profile_hash'] != routine_host_profile_hash(intent.scenario)
                or 'clock_origin_s' in binding and binding['clock_origin_s'] != goal.parameters.get('routine_clock_origin_s', 0.)):
            raise PlannerError('ROUTINE_RECOMPILE_REQUIRED', 'Изменён профиль составного исполнения или начало отсчёта процедуры', goal=goal.name)
        from mission_planner.domain.routine_conditions import condition_spec
        for rule in goal.parameters.get("routine_abort_conditions", []):
            condition_spec(rule, sandbox=intent.scenario.sandbox)
        # Здесь проверяются форма и единицы. Ложь при start=0 не запрещает
        # размещение позже; пригодность каждого слота вычисляется отдельно.
        routine_allowed(goal, 0., sandbox=intent.scenario.sandbox)


def routine_allowed(goal, start_s, *, duration_s=None, sandbox=True):
    """Hard-предусловия времени: значения приводятся к единицам правила.

Другие физические предусловия требуют сценарного обработчика. Неизвестная
переменная не получает выдуманного начального состояния/нулевого значения.
"""
    from mission_planner.domain.routine_conditions import condition_spec, condition_value
    origin = goal.parameters.get('routine_clock_origin_s', 0.)
    if type(origin) not in (int, float) or not math.isfinite(origin):
        raise PlannerError('ROUTINE_CLOCK_INVALID', 'Начало отсчёта процедуры должно быть конечным числом секунд')
    allowed = True
    action = SimpleNamespace(start_s=start_s, duration_s=goal.duration_s if duration_s is None else duration_s,
                             parameters=goal.parameters)
    for rule in goal.parameters.get("routine_preconditions", []):
        _, _, fields, _ = condition_spec(rule, sandbox=sandbox)
        if fields:
            continue  # Фактическое состояние проверяется физическим provider/L3.
        result, _ = condition_value(rule, action, {"time_s": start_s, "values": {}, "units": {}}, sandbox=sandbox)
        allowed = allowed and result
    return allowed
