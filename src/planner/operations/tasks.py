"""Одна MSB операция для композиции установленных шагов любого эксперимента."""

from planner.errors import PlannerError
from planner.operations.workflow import PlannerOperation


class RunTask(PlannerOperation):
    """Новые приборы добавляют реализацию ScenarioTask, а не операции ядра."""

    OPERATION = 'run_task'

    def _run_task(self, obj, attributes):
        """task — имя из установленного реестра; остальные поля — вход шага."""
        name = attributes.get('task')
        if not isinstance(name, str) or not name:
            raise PlannerError('TASK_REQUIRED', 'Выберите зарегистрированный шаг сценария')
        task = self.planner.registry.task(name)(self.planner)
        return task.execute(obj, {key: value for key, value in attributes.items() if key != 'task'})
