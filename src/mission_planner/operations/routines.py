"""Применение сохранённой процедуры через тот же MSB API для Python и браузера."""

from mission_planner.domain import ConstraintSpec
from mission_planner.operations.workflow import PlannerOperation
from mission_planner.domain.routines import validate_routine_bindings


class InstantiateRoutine(PlannerOperation):
    """Новая цель и снимок задачи; исходная библиотека и старые планы неизменны."""

    OPERATION = "instantiate_routine"

    def _instantiate_routine_experimentintent(self, obj, attributes):
        """Все модели определяет установленный обработчик выбранной процедуры."""
        project = self.planner.project
        definition = project.get_item(attributes["routine_name"])
        constraints = {item.name: item for item in project.get_items() if isinstance(item, ConstraintSpec)}
        result = self.planner.routines.instantiate(definition, obj, name=attributes["goal_name"],
            target_id=attributes["target_id"], parameters=attributes["parameters"],
            windows=attributes["windows"], priority=attributes.get("priority", 1.),
            optional=attributes.get("optional", False), constraints=constraints, engines=self.planner.registry)
        validate_routine_bindings(result)
        return self.keep(result)
