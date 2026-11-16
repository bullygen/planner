"""MSB: allocate_mission только spacecraft; refine_mission общий для трёх сценариев."""

from mission_planner.domain import MissionAllocation, MissionProgress, ScheduleCandidate
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


class AllocateMission(ScenarioTask):
    """Распределить полную программу по окнам, не запуская годовую GDS-матрицу."""

    TASK = "allocate_mission"
    PARAMETERS_SCHEMA = object_schema({'windows': {'type': 'array'}, 'groups': {'type': ['array', 'null']},
        'objective': {'enum': ['feasibility', 'scientific_value', 'priority', 'urgency']}, 'time_limit_s': {'type': 'number'},
        'node_limit': {'type': 'integer'}, 'max_assignment_pairs': {'type': 'integer'}},
        required=('windows',), error_code='MISSION_ALLOCATION_CONFIG')
    RESULT_TYPES = (MissionAllocation,)

    def run_experimentintent(self, obj, attributes):
        """windows обязательны; groups и явная цель MILP хранятся в результате."""
        from mission_planner.plugins.outer.spacecraft.mission import allocate_mission
        allowed = {"windows", "groups", "objective", "time_limit_s", "node_limit", "max_assignment_pairs"}
        from mission_planner.errors import PlannerError
        if set(attributes) - allowed:
            raise PlannerError("MISSION_ALLOCATION_CONFIG", "Неизвестный параметр назначения")
        return self.keep(allocate_mission(self.planner.materialize(obj), **attributes))


class RefineMission(ScenarioTask):
    """Уточнить одно следующее окно, сохраняя причинную историю и неудачи."""

    TASK = "refine_mission"
    RESULT_TYPES = (MissionProgress,)
    PUBLICATION_TYPES = (ScheduleCandidate,)

    def _refine(self, allocation, progress=None):
        from mission_planner.plugins.scheduler.mission import refine_next_window
        result = refine_next_window(allocation, self.engine("scheduler", allocation.intent.scenario),
                                    self.engine("twin", allocation.intent.scenario), progress=progress)
        # Отдельный ScheduleCandidate можно открыть, редактировать и моделировать
        # теми же существующими операциями; progress хранит его полную версию.
        if result.last_attempt is not None:
            same_schedule = result.schedule is not None and result.schedule.to_dict() == result.last_attempt.to_dict()
            result.last_attempt = self.keep(result.last_attempt.clone())
            if same_schedule:
                result.schedule = result.last_attempt.clone()
        return self.keep(result)

    def run_missionallocation(self, obj, attributes):
        """Первое окно ещё не содержит прошлых целей; будущие остаются в allocation."""
        return self._refine(self.planner.materialize(obj))

    def run_missionprogress(self, obj, attributes):
        """При повторе после отказа переиспользуется только последний успешный prefix."""
        obj = self.planner.materialize(obj)
        return self._refine(obj.allocation, obj)


TASKS = (AllocateMission, RefineMission)
