"""Общие оконные контракты L1/L2, без модели ресурсов космического аппарата."""

from typing import Any, Literal
from mission_planner.domain.models import Entity
from mission_planner.domain.models import ExperimentIntent
from mission_planner.domain.models import ScheduleCandidate


class MissionAllocation(Entity):
    """Общий контракт: программа и назначение окон; не сертификат исполнения L3."""

    intent: ExperimentIntent
    """Полная программа, включая ещё не уточнённые будущие цели и физический контекст."""
    windows: list[dict[str, Any]]
    """Непересекающиеся окна: window_id/start_s/end_s/quantum_s; дополнительные поля определяет модуль назначения."""
    groups: list[dict[str, Any]] = []
    """Неделимые группы goal_ids с group_id, minimum_span_s и необязательным maximum_span_s; все цели группы получают одно окно."""
    assignments: dict[str, list[str]] = {}
    """window_id → назначенные goal IDs; начало действий определит локальный GDS."""
    omitted_goal_ids: list[str] = []
    """Необязательные цели, не выбранные в предварительное назначение."""
    status: Literal["ALLOCATED", "INFEASIBLE_RELAXATION", "SEARCH_LIMIT"] = "SEARCH_LIMIT"
    """ALLOCATED подтверждает назначение и его необходимые условия, не геометрию и динамику."""
    configuration: dict[str, Any] = {}
    """Метод назначения и явно заданные цель и ограничения."""
    summary: dict[str, Any] = {}
    """Размер задачи, границы MILP, хэш назначения и отдельные компоненты программы."""
    required_fields = ("intent", "windows")


class MissionProgress(Entity):
    """Общий причинный prefix и оставшаяся программа."""

    allocation: MissionAllocation
    """Полная исходная программа и её распределение на кампании."""
    schedule: ScheduleCandidate | None = None
    """Последний успешно проверенный prefix; horizon_s указывает границу подтверждённого времени."""
    processed_window_ids: list[str] = []
    """Хронологически обработанные окна; ещё не обработанные не считаются выполненными."""
    status: Literal["PARTIAL", "REFINED", "REPAIR_REQUIRED"] = "PARTIAL"
    """REFINED означает проверку всех заданных окон, а не автоматически всего годового горизонта."""
    last_attempt: ScheduleCandidate | None = None
    """Последняя попытка, включая неудачную; подтверждённый prefix при отказе сохраняется."""
    history: list[dict[str, Any]] = []
    """Окна, ограничения сетки GDS, статусы целей и причины неудачных попыток."""
    required_fields = ("allocation",)


def allocation_hash(allocation):
    """Связать назначение с программой и окнами без циклического receipt."""
    from mission_planner.storage.local_project_store import digest
    return digest({"intent": allocation.intent.to_dict(), "windows": allocation.windows,
                   "groups": allocation.groups, "assignments": allocation.assignments,
                   "omitted_goal_ids": allocation.omitted_goal_ids, "configuration": allocation.configuration})
