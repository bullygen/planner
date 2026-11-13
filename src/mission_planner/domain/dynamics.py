"""Общий контракт ответа L3 без знания физики конкретного цифрового двойника."""
from mission_planner.domain.models import TwinRunResult
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError


def checked_twin_result(result, schedule, *, expected_hash):
    """Проверить тип ответа и связь с неизменённым физическим входом.

    Здесь не проверяется истинность уравнений внешней библиотеки. Физический
    отказ остаётся в success/feedback; ошибка интерфейса вызывает PlannerError.
    """
    if schedule_hash(schedule) != expected_hash:
        raise PlannerError('TWIN_INPUT_CHANGED', 'Цифровой двойник изменил физический вход проверки')
    if not isinstance(result, TwinRunResult):
        raise PlannerError('TWIN_RESULT_INVALID', 'Цифровой двойник должен вернуть TwinRunResult')
    if schedule_hash(result.schedule) != expected_hash:
        raise PlannerError('TWIN_RESULT_MISMATCH', 'Ответ двойника относится к другому расписанию')
    from mission_planner.domain.routine_conditions import validate_condition_assessment
    validate_condition_assessment(schedule, result)
    return result
