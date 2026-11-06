"""L2 antennaarray: последовательные GDS окна с полным replay приводов L3."""

from mission_planner.app.registry import engine_spec
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.antenna.antenna import allocate_antenna
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window


class AntennaWindowScheduler:
    """Полная программа антенной сети; модель ресурсов spacecraft не вызывается."""

    SCENARIOS = ("antennaarray",)

    def __init__(self):
        self.local = GdsScheduler()
        self.twin = AntennaTwin()
        self.spec = engine_spec(type(self), "scheduler", "antenna_windows", repair=True,
            local_window=True, local_quantum=True, block_configuration_revalidation=True,
            physical_checks=True, external_durations=True, hierarchical_session=True)

    def with_twin(self, twin):
        """Окна и итоговая проверка используют один выбранный исполнитель."""
        from copy import copy
        bound = copy(self)
        bound.twin, bound.local = twin, self.local.with_twin(twin)
        return bound

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Проверить результат выбранным локальным L2 и переданным L3."""
        return self.local.check(schedule, twin=twin, dynamics=dynamics,
            revalidate_block_configuration=revalidate_block_configuration)

    def plan(self, intent):
        """Завершить все заданные окна; проверенный prefix не равен полной задаче."""
        settings = intent.scenario.config.get("antenna_windows", {})
        allocation = allocate_antenna(intent, **settings)
        progress = None
        while progress is None or progress.status == "PARTIAL":
            progress = refine_next_window(allocation, self.local, self.twin, progress=progress)
        result = progress.schedule if progress.status == "REFINED" else progress.last_attempt
        result.diagnostics["antenna_windows"] = {"status": progress.status, "history": progress.history,
            "full_horizon_s": intent.scenario.horizon_s, "validated_until_s": progress.provenance["validated_until_s"],
            "allocation_hash": allocation.summary["allocation_hash"],
            "max_gds_grid_cells": max(h["gds_grid_cells"] for h in progress.history),
            "state_mode": "full-prefix-replay; original epoch and initial station states"}
        return result

    def repair(self, schedule, feedback, *, window_s=None, goal_ids=None, revalidate_block_configuration=False, quantum_s=None):
        """Перепланировать только выбранное окно, проверяя полную причинную историю."""
        if window_s is None:
            raise PlannerError("ANTENNA_REPAIR_WINDOW_REQUIRED", "Выберите окно локального исправления антенной программы")
        return self.local.repair(schedule, feedback, window_s=window_s, goal_ids=goal_ids,
            revalidate_block_configuration=revalidate_block_configuration, quantum_s=quantum_s)
