"""Одинаковый интерфейс шагов расчёта: данные и контекст, без новых MSB операций."""

from copy import copy
from functools import partial
from typing import ClassVar

from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor, object_schema


def task_handler(task, kind):
    key = kind.__name__.lower()
    if type(task) is ProjectTask:
        return partial(task.function, task) if key in task.inputs else None
    return getattr(task, 'run_' + key, None)


def _descriptor(task, provider_id, provider_version):
    """Publish a step through the same declared contract as an ordinary MSB verb.

    Only implemented input handlers are inspected. Parameter schemas and
    result types must be declared by the provider, never guessed from code.
    An external entity type can be supplied explicitly in INPUT_TYPES.
    """
    from planner.domain import DOMAIN_TYPES
    inputs = tuple(kind for kind in getattr(task, 'INPUT_TYPES', DOMAIN_TYPES)
                   if callable(task_handler(task, kind)))
    formats = {kind.__name__: tuple(task.INPUT_FORMATS[kind.__name__.lower()])
               for kind in inputs if kind.__name__.lower() in task.INPUT_FORMATS}
    return OperationDescriptor(id=task.TASK, provider_id=provider_id, provider_version=provider_version,
        role=task.ROLE, input_types=inputs, result_types=task.RESULT_TYPES,
        parameters_schema=task.PARAMETERS_SCHEMA, result_schema=task.RESULT_SCHEMA,
        parameter_variants=task.PARAMETER_VARIANTS,
        input_format_variants=formats, result_formats=task.RESULT_FORMATS,
        publication_types=task.PUBLICATION_TYPES, contract_version=task.CONTRACT_VERSION,
        task=task.TASK, side_effect_class='read' if task.READ_ONLY else task.SIDE_EFFECT_CLASS,
        execution_kind='interactive' if task.READ_ONLY else task.EXECUTION_KIND,
        permissions=('read',) if task.READ_ONLY else ('write',),
        description=task.__doc__ or '', request_validator=task.validate_parameters)

class ProjectTask:
    """Доверенная реализация шага; методы run_<тип> задают поддерживаемые входы."""

    TASK = ''
    READ_ONLY = False
    SIDE_EFFECT_CLASS = 'publish'
    """Use 'external' for commands with effects outside the immutable project store."""
    EXECUTION_KIND = 'worker'
    """Очередь и бюджет вычислительного шага: worker или trainer; задаёт плагин."""
    INPUT_FORMATS: ClassVar = {}
    PARAMETERS_SCHEMA = object_schema()
    PARAMETER_VARIANTS: ClassVar = {}
    RESULT_TYPES = ()
    RESULT_SCHEMA: ClassVar = {}
    RESULT_FORMATS = ()
    PUBLICATION_TYPES = ()
    ROLE = 'task'
    CONTRACT_VERSION = '1.0'

    operation_descriptor = classmethod(_descriptor)

    def __call__(self, planner):
        """Изолировать контекст вызова функции так же, как при создании экземпляра класса."""
        context = copy(self)
        context.planner = planner
        return context

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        """Optional cheap semantic admission; physical computation remains in the handler."""
        return

    @classmethod
    def submission_budget(cls, obj, attributes):
        """Optional fixed budget read from the immutable input before enqueue.

        Return None for ordinary tasks. A declared budget is authoritative:
        conflicting caller overrides are rejected rather than silently changed.
        """
        return

    @classmethod
    def execution_requirements(cls, obj, attributes):
        """Optional trusted process requirements; never Python paths from JSON."""
        return {}

    def __init__(self, planner):
        self.planner = planner

    def keep(self, entity):
        """Сохранение результата через общую версионируемую границу приложения."""
        if self.READ_ONLY:
            raise PlannerError('TASK_READ_ONLY', 'Представление не сохраняет новые результаты')
        from planner.runtime.runs.results import keep_result
        return keep_result(self.planner, entity, namespace=self.TASK)

    def engine(self, kind, snapshot):
        """Физику выбирает профиль эксперимента по общему реестру движков."""
        return self.planner.registry.resolve(kind, snapshot)

def project_task(name, inputs, results, *, read_only=False, input_formats=None,
                  parameters_schema=None, parameter_variants=None, result_schema=None,
                  result_formats=(), publication_types=(), execution_kind='worker'):
    """Задать единый обработчик нескольких входных типов и контракт установленного шага."""
    def declare(function):
        task = ProjectTask(None)
        task.TASK = name
        task.inputs = inputs
        task.function = function
        task.__doc__ = function.__doc__
        task.READ_ONLY = read_only
        task.EXECUTION_KIND = execution_kind
        task.RESULT_TYPES = results
        task.RESULT_FORMATS = result_formats
        task.PUBLICATION_TYPES = publication_types
        task.INPUT_FORMATS = input_formats or {}
        task.RESULT_SCHEMA = result_schema or {}
        task.PARAMETER_VARIANTS = parameter_variants or {}
        if parameters_schema is not None:
            task.PARAMETERS_SCHEMA = parameters_schema
        task.operation_descriptor = partial(_descriptor, task)
        return task
    return declare
