"""Структурные Python-интерфейсы движков; inputs/outputs — сущности MSB."""

from typing import Protocol

from mission_planner.domain import (
    DynamicConstraintFeedback,
    EngineSpec,
    ExperimentIntent,
    ScheduleCandidate,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
    RoutineDefinition,
    ObservationGoal,
)


class RoutineCompiler(Protocol):
    """Установленная сценарная фабрика цели; не запускает физику и не импортирует код проекта."""

    ID: str
    VERSION: str
    SCENARIOS: tuple[str, ...]

    def compile(self, definition: RoutineDefinition, parameters: dict, scenario, *, engines,
                name: str, target_id: str, windows: list, priority: float, optional: bool,
                constraints: dict) -> ObservationGoal:
        """Реализовать все выбранные модели/условия либо отклонить неподдерживаемые."""
        ...


class SchedulerEngine(Protocol):
    """Планирование/repair за общей границей ограничений."""

    spec: EngineSpec

    def check(self, schedule: ScheduleCandidate, *, twin, revalidate_block_configuration=False, dynamics=True) -> ScheduleCandidate:
        """Независимая проверка структуры и динамики после ручного изменения."""
        ...

    def plan(self, intent: ExperimentIntent) -> ScheduleCandidate: ...
    def repair(self, schedule: ScheduleCandidate, feedback: DynamicConstraintFeedback) -> ScheduleCandidate: ...


class TwinEngine(Protocol):
    """Исполнение проверенного плана и структурированный feedback."""

    spec: EngineSpec

    def simulate_nominal(self, schedule: ScheduleCandidate, seed: int) -> TwinRunResult: ...


class SyntheticObservationEngine(Protocol):
    """Научные данные только для реально выполненных действий."""

    spec: EngineSpec

    def exposure_actions(self, schedule: ScheduleCandidate) -> list[str]:
        """ID научных действий для знаменателя exposure; служебные действия исключены."""
        ...

    def generate(self, execution: TwinRunResult, seed: int) -> SyntheticDataset: ...


class ScienceEvaluator(Protocol):
    """Оценка science отделена от генератора измерений."""

    spec: EngineSpec

    def infer(self, data: SyntheticDataset) -> ScienceEvaluation: ...
