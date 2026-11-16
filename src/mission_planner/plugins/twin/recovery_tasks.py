"""Общий шаг recovery: формат события принадлежит выбранному twin-плагину."""

from mission_planner.domain import ScheduleCandidate
from mission_planner.plugins.twin.recovery import repair_case
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


class RecoverSchedule(ScenarioTask):
    """Восстановить будущее расписание после события и сохранить проверенный план."""

    TASK = 'recover_schedule'
    PARAMETERS_SCHEMA = object_schema({'event': {'type': 'object'}, 'window_s': {'type': 'array', 'minItems': 2, 'maxItems': 2},
        'goal_ids': {'type': 'array', 'minItems': 1, 'uniqueItems': True, 'items': {'type': 'string', 'minLength': 1}}},
        required=('event', 'window_s', 'goal_ids'), error_code='RECOVERY_CONFIGURATION_INVALID')
    RESULT_TYPES = (ScheduleCandidate,)

    def run_schedulecandidate(self, obj, attributes):
        return self.keep(repair_case(self.planner.materialize(obj), self.planner.registry, attributes))
