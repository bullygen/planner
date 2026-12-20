"""Обработчик шага MSB и его единственный контракт для всех интерфейсов."""

from copy import copy
from functools import partial

from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor


class ProjectTask:
    """Объявление поставщика. Контекст отдельного вызова получает свой planner."""

    def __init__(self, function, *, name, inputs, results, read_only=False, execution_kind='worker',
                 limits=None, validate_for_model=None, **contract):
        self.name = name
        self.function = function
        self.read_only = read_only
        self.execution_kind = execution_kind
        self.limits = limits
        self.validate_for_model = validate_for_model
        self.contract = dict(input_types=inputs, result_types=results, **contract)

    def operation_descriptor(self, provider_id, provider_version):
        return OperationDescriptor(id=self.name, provider_id=provider_id, provider_version=provider_version,
            role='task', description=self.function.__doc__ or '', permissions=('read',) if self.read_only else ('write',),
            execution_kind='interactive' if self.read_only else self.execution_kind,
            **(self.contract | {'side_effect_class': 'read'} if self.read_only else self.contract))

    def run(self, planner, obj, attributes):
        context = copy(self)
        context.planner = planner
        return self.function(context, obj, attributes)

    def keep(self, entity):
        """Сохранить результат с именем шага в общем хранилище проекта."""
        if self.read_only:
            raise PlannerError('TASK_READ_ONLY', 'Представление не сохраняет новые результаты')
        from planner.runtime.runs.results import keep_result
        return keep_result(self.planner, entity, namespace=self.name)


def project_task(name, inputs, results, **options):
    """Объявить шаг для перечисленных классов входов и результатов."""
    return partial(ProjectTask, name=name, inputs=inputs, results=results, **options)
