"""Общий шаг recovery: формат события принадлежит выбранному twin-плагину."""

from mission_planner.plugins.twin.recovery import repair_case
from mission_planner.ports.tasks import ScenarioTask


class RecoverSchedule(ScenarioTask):
    """Восстановить будущее расписание после события и сохранить проверенный план."""

    TASK = 'recover_schedule'

    def run_schedulecandidate(self, obj, attributes):
        return self.keep(repair_case(self.planner.materialize(obj), self.planner.registry, attributes))
