"""Общие оконные контракты L1/L2, без модели ресурсов космического аппарата."""

from typing import Annotated, Any, Literal

from msb_arch import NotNone

from planner.domain.models import Entity, ExperimentIntent, ScheduleCandidate


class MissionAllocation(Entity):
    """Общий контракт: программа и назначение окон; не сертификат исполнения L3."""

    intent: Annotated[ExperimentIntent, NotNone()]
    """Полная программа, включая ещё не уточнённые будущие цели и физический контекст."""
    windows: Annotated[list[dict[str, Any]], NotNone()]
    """Непересекающиеся окна: window_id/start_s/end_s/quantum_s/goal_ids; дополнительные поля определяет модуль назначения."""
    groups: list[dict[str, Any]] = []
    """Неделимые группы goal_ids с group_id, minimum_span_s и необязательным maximum_span_s; все цели группы получают одно окно."""
    omitted_goal_ids: list[str] = []
    """Необязательные цели, не выбранные в предварительное назначение."""
    status: Literal["ALLOCATED", "INFEASIBLE_RELAXATION", "SEARCH_LIMIT"] = "SEARCH_LIMIT"
    """ALLOCATED подтверждает назначение и его необходимые условия, не геометрию и динамику."""
    configuration: dict[str, Any] = {}
    """Метод назначения и явно заданные цель и ограничения."""
    summary: dict[str, Any] = {}
    """Размер задачи, границы MILP, сведения о назначении и компоненты программы."""


class MissionProgress(Entity):
    """Общий причинный prefix и оставшаяся программа."""

    allocation: Annotated[MissionAllocation, NotNone()]
    """Полная исходная программа и её распределение на кампании."""
    schedule: ScheduleCandidate | None = None
    """Последний успешно проверенный prefix; horizon_s указывает границу подтверждённого времени."""
    status: Literal["PARTIAL", "REFINED", "REPAIR_REQUIRED"] = "PARTIAL"
    """REFINED означает проверку всех заданных окон, а не автоматически всего годового горизонта."""
    last_attempt: ScheduleCandidate | None = None
    """Неудачная попытка при REPAIR_REQUIRED. Подтверждённое расписание сохраняется отдельно."""
    history: list[dict[str, Any]] = []
    """Окна, ограничения сетки GDS, статусы целей и причины неудачных попыток."""


def allocation_hash(allocation):
    """Связать назначение с программой и окнами без циклического receipt."""
    from planner.domain.content import digest
    return digest({"intent": allocation.intent.to_dict(), "windows": allocation.windows,
                   "groups": allocation.groups,
                   "omitted_goal_ids": allocation.omitted_goal_ids, "configuration": allocation.configuration})
