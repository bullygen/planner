"""L2 antennaarray: последовательные GDS окна с полным replay приводов L3."""

from planner.plugins.outer.antenna.antenna import allocate_antenna
from planner.plugins.scheduler.windows import WindowScheduler


class AntennaWindowScheduler(WindowScheduler):
    """Полная программа антенной сети; модель ресурсов spacecraft не вызывается."""

    DOMAINS = ("antennaarray",)
    PLUGIN_ID = "antenna_windows"
    hierarchical_session = False

    def plan(self, intent):
        """Завершить все заданные окна; проверенный prefix не равен полной задаче."""
        settings = intent.snapshot.config.get("antenna_windows", {})
        allocation = allocate_antenna(intent, **settings)
        result, _ = self._refine_windows(intent, allocation, 'antenna_windows',
            'full-prefix-replay; original epoch and initial station states')
        return result
