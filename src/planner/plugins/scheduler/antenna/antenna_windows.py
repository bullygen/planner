"""L2 antennaarray: последовательные GDS окна с полным replay приводов L3."""

from planner.runtime.implementation import engine_spec
from planner.errors import PlannerError
from planner.plugins.outer.antenna.antenna import allocate_antenna
from planner.plugins.twin.antenna.antennaarray import AntennaTwin
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.windows import WindowScheduler


class AntennaWindowScheduler(WindowScheduler):
    """Полная программа антенной сети; модель ресурсов spacecraft не вызывается."""

    SCENARIOS = ("antennaarray",)

    def __init__(self):
        self.local = GdsScheduler()
        self.twin = AntennaTwin()
        self.spec = engine_spec(type(self), "scheduler", "antenna_windows", repair=True,
            local_window=True, local_quantum=True, block_configuration_revalidation=True,
            physical_checks=True, external_durations=True, hierarchical_session=True)

    def plan(self, intent):
        """Завершить все заданные окна; проверенный prefix не равен полной задаче."""
        settings = intent.scenario.config.get("antenna_windows", {})
        allocation = allocate_antenna(intent, **settings)
        result, _ = self._refine_windows(intent, allocation, 'antenna_windows',
            'full-prefix-replay; original epoch and initial station states')
        return result

    def repair(self, schedule, feedback, *, window_s=None, goal_ids=None, revalidate_block_configuration=False, quantum_s=None):
        """Перепланировать только выбранное окно, проверяя полную причинную историю."""
        if window_s is None:
            raise PlannerError("ANTENNA_REPAIR_WINDOW_REQUIRED", "Выберите окно локального исправления антенной программы")
        return self.local.repair(schedule, feedback, window_s=window_s, goal_ids=goal_ids,
            revalidate_block_configuration=revalidate_block_configuration, quantum_s=quantum_s)
