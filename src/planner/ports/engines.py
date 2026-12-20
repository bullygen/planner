"""Структурные Python-интерфейсы движков; inputs/outputs — сущности MSB."""

from typing import Protocol

from planner.domain import (
    DynamicConstraintFeedback,
    EngineSpec,
    ExperimentIntent,
    ScheduleCandidate,
    TwinRunResult,
)


class SchedulerEngine(Protocol):
    """Планирование/repair за общей границей ограничений."""

    spec: EngineSpec

    def with_twin(self, twin: "TwinEngine") -> "SchedulerEngine":
        """Вернуть отдельный L2, использующий этот L3 для своих физических проверок."""
        ...

    def check(self, schedule: ScheduleCandidate, *, twin, revalidate_block_configuration=False, dynamics=True) -> ScheduleCandidate:
        """Независимая проверка структуры и динамики после ручного изменения."""
        ...

    def plan(self, intent: ExperimentIntent) -> ScheduleCandidate: ...
    def repair(self, schedule: ScheduleCandidate, feedback: DynamicConstraintFeedback) -> ScheduleCandidate: ...


class TwinEngine(Protocol):
    """Исполнение проверенного плана и структурированный feedback."""

    spec: EngineSpec

    def simulate_nominal(self, schedule: ScheduleCandidate, seed: int) -> TwinRunResult: ...
