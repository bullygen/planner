"""Структурные Python-интерфейсы движков; inputs/outputs — сущности MSB."""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from mission_planner.domain import (
    DynamicConstraintFeedback,
    EngineSpec,
    ExperimentIntent,
    ObservationGoal,
    PlanEvaluation,
    RoutineDefinition,
    ScheduleCandidate,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
)


class OuterEngine(Protocol):
    """Внешний L1 с объявленными режимами и собственными JSON-параметрами.

    spec.capabilities['optimizer_modes'] сопоставляет режим со схемой его
    параметров. Общая операция передаёт только запрошенные параметры;
    evaluator возвращает настоящую оценку выбранной цепочки L2–L4.
    """

    spec: EngineSpec

    def optimize(self, intent: ExperimentIntent, variables: list[dict],
                 evaluator: Callable[[ExperimentIntent], PlanEvaluation], directory: Path,
                 *, mode: str = 'pareto', control=None, progress=None,
                 **parameters: Any) -> dict:
        """Вернуть фронт, число оценок и единицы по общему контракту результата."""
        ...


class SensitivityEngine(Protocol):
    """Дополнительный режим L1; объявляется только реализующим его модулем."""

    def sensitivity(self, intent: ExperimentIntent, configurations: list[dict],
                    evaluator: Callable[[ExperimentIntent], PlanEvaluation], directory: Path,
                    *, control=None, progress=None, **parameters: Any) -> dict:
        """Вернуть отдельные оценки конфигураций и результаты анализа."""
        ...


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
