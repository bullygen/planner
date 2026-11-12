"""Исходные задания общего опыта и отдельно учтённые дополнения планировщика.

Подготовленные цели сохраняют своё содержание. L2 может добавить служебные
цели, но не заменяет исходное задание и не теряет его связь с составом опыта.
Это проверка согласованности данных, а не криптографическая подпись пользователя.
"""

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


def goal_identities(goals):
    """Зафиксировать содержание каждой цели независимо от имени её контейнера."""
    return {goal.name: digest(goal.to_dict()) for goal in goals.get_items()}


def constraint_identities(scenario):
    """Содержание именованных правил; дополнения L2 учитываются отдельно."""
    result = {}
    rules = scenario.config.get("constraints", [])
    if not isinstance(rules, list):
        raise PlannerError("SYSTEM_CONSTRAINT_INVALID", "Правила программы должны быть списком")
    for raw in rules:
        rule = raw.to_dict() if hasattr(raw, "to_dict") else raw
        if (
            not isinstance(rule, dict)
            or not isinstance(rule.get("name"), str)
            or not rule["name"]
            or rule["name"] in result
        ):
            raise PlannerError(
                "SYSTEM_CONSTRAINT_INVALID", "Правила программы должны иметь разные непустые имена"
            )
        result[rule["name"]] = digest(rule)
    return result


def _origin(subject):
    stamp = subject.scenario.provenance.get("system_program")
    own = subject.provenance.get("system_program")
    if stamp is None and own is None:
        return None
    if not isinstance(stamp, dict) or own is not None and own != stamp:
        raise PlannerError(
            "SYSTEM_PROGRAM_ORIGIN_CHANGED",
            "Связь программы с составом изменена; подготовьте программу заново",
        )
    expected = stamp.get("goal_identities")
    if not isinstance(expected, dict) or any(not isinstance(value, str) for value in expected.values()):
        raise PlannerError(
            "SYSTEM_PROGRAM_RECOMPILE_REQUIRED",
            "У этой сохранённой программы нет проверки исходных целей; подготовьте её из состава заново",
        )
    if "constraint_identities" in stamp and not isinstance(stamp["constraint_identities"], dict):
        raise PlannerError("SYSTEM_PROGRAM_ORIGIN_CHANGED", "Повреждено описание исходных правил программы")
    return stamp


def _declared_goals(stamp, actual):
    expected = stamp["goal_identities"]
    if any(actual.get(name) != identity for name, identity in expected.items()):
        raise PlannerError(
            "SYSTEM_GOALS_CHANGED",
            "Исходные цели изменены; отредактируйте общий состав и заново подготовьте программу",
        )


def validate_program_origin(subject):
    """Проверить полный вход публичной операции, включая сохранённые дополнения L2.

    Внутренний пробный префикс симулятора не является полной программой; эта
    проверка применяется к входу операции планировщика, а не к каждой пробе L3.
    """
    stamp = _origin(subject)
    if stamp is None:
        return
    actual = goal_identities(subject.goals)
    _declared_goals(stamp, actual)
    derived = subject.provenance.get("system_generated_goals", {})
    if (
        not isinstance(derived, dict)
        or set(derived) & set(stamp["goal_identities"])
        or actual != {**stamp["goal_identities"], **derived}
    ):
        raise PlannerError(
            "SYSTEM_GOALS_CHANGED", "Набор целей изменён вне подготовки программы или расчёта L2"
        )
    actual = constraint_identities(subject.scenario)
    expected = stamp.get("constraint_identities", {})
    derived = subject.provenance.get("system_generated_constraints", {})
    if not isinstance(derived, dict) or set(derived) & set(expected) or actual != {**expected, **derived}:
        code = (
            "SYSTEM_PROGRAM_CONSTRAINTS_CHANGED"
            if "constraint_identities" in stamp
            else "SYSTEM_PROGRAM_RECOMPILE_REQUIRED"
        )
        raise PlannerError(code, "Правила изменены; подготовьте программу из общего состава заново")


def record_program_result(source, result):
    """Сохранить добавленные L2 цели после проверки неизменности исходных заданий.

    Отметка находится в provenance результата, поэтому не меняет физическую
    постановку, расписание или действующий checked_hash.
    """
    stamp = _origin(source)
    if stamp is None:
        if _origin(result) is not None:
            raise PlannerError("SYSTEM_PROGRAM_ORIGIN_CHANGED", "L2 приписал ответ другому составу опыта")
        return result
    if _origin(result) != stamp:
        raise PlannerError("SYSTEM_PROGRAM_ORIGIN_CHANGED", "L2 потерял связь с исходным составом опыта")
    actual = goal_identities(result.goals)
    _declared_goals(stamp, actual)
    derived = {name: identity for name, identity in actual.items() if name not in stamp["goal_identities"]}
    if derived:
        result.provenance["system_generated_goals"] = derived
    else:
        result.provenance.pop("system_generated_goals", None)
    actual = constraint_identities(result.scenario)
    expected = stamp.get("constraint_identities", {})
    if any(actual.get(name) != identity for name, identity in expected.items()):
        raise PlannerError("SYSTEM_PROGRAM_CONSTRAINTS_CHANGED", "L2 изменил исходные правила программы")
    derived = {name: identity for name, identity in actual.items() if name not in expected}
    if derived:
        result.provenance["system_generated_constraints"] = derived
    else:
        result.provenance.pop("system_generated_constraints", None)
    return result
