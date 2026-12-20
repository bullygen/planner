"""Одна MSB операция для композиции установленных шагов любого эксперимента."""

from planner.operations.workflow import PlannerOperation
from planner.ports.tasks import task_handler


class RunTask(PlannerOperation):
    """Новые приборы добавляют реализацию ProjectTask, а не операции ядра."""

    OPERATION = 'run_task'

    def _run_task(self, obj, attributes):
        """task — имя из установленного реестра; остальные поля — вход шага."""
        task = self.planner.registry.task(attributes['task'])(self.planner)
        # The MSB interceptor has checked the input type and format against this task.
        handler = next(method for base in type(obj).__mro__
                       if callable(method := task_handler(task, base)))
        return handler(obj, {key: value for key, value in attributes.items() if key != 'task'})
