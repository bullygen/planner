"""Дополнительные интерфейсы L3 и его соединения с публичным GDS API."""
from typing import Protocol

from mission_planner.domain import ScenarioSnapshot, ScheduleCandidate, TwinRunResult
from mission_planner.ports.engines import TwinEngine


class PlanningTwinEngine(TwinEngine, Protocol):
    """Физический прогноз неполной программы без сертификата полного расписания."""

    def forecast_prefix(self, schedule: ScheduleCandidate, seed: int = 42) -> TwinRunResult:
        """Вернуть физику заданных команд; вход остаётся DRAFT, не исполнением MSB."""
        ...


class GdsDynamicsContext(Protocol):
    """Отдельный контекст одного поиска; физика принадлежит выбранному L3."""

    initial_state: list[float] | tuple[float, ...]
    resource_name: str
    counters: dict

    def install(self, problem, *, operation_wrapper=None) -> None:
        """Подключить duration/transition providers через обычный Python API gds."""
        ...


class GdsDynamicsAdapter(Protocol):
    """Связующий модуль объявляет правила обмена; общий GDS не знает новую физику."""

    def prepare(self, scenario: ScenarioSnapshot, goals: list, *, twin: PlanningTwinEngine,
                origin_s: float, planning_quantum_s: float, prefix: ScheduleCandidate | None,
                forecast_end_s: float, constraint_goals: list) -> GdsDynamicsContext:
        """Создать независимый контекст из явных входов и полного предшествующего плана."""
        ...
