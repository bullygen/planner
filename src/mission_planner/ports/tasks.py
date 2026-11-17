"""Одинаковый интерфейс шагов сценария: данные и контекст, без новых MSB операций."""

from typing import ClassVar

from mission_planner.errors import PlannerError
from mission_planner.ports.operation import OperationDescriptor, object_schema


class ScenarioTask:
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

    @classmethod
    def operation_descriptor(cls, provider_id, provider_version):
        """Publish a step through the same declared contract as an ordinary MSB verb.

        Only implemented input handlers are inspected. Parameter schemas and
        result types must be declared by the provider, never guessed from code.
        An external entity type can be supplied explicitly in INPUT_TYPES.
        """
        from mission_planner.domain import DOMAIN_TYPES
        inputs = getattr(cls, 'INPUT_TYPES', tuple(kind for kind in DOMAIN_TYPES
            if callable(getattr(cls, 'run_' + kind.__name__.lower(), None))))
        formats = {kind.__name__: tuple(cls.INPUT_FORMATS[kind.__name__.lower()])
                   for kind in inputs if kind.__name__.lower() in cls.INPUT_FORMATS}
        return OperationDescriptor(id=cls.TASK, provider_id=provider_id, provider_version=provider_version,
            role=cls.ROLE, input_types=inputs, result_types=cls.RESULT_TYPES,
            parameters_schema=cls.PARAMETERS_SCHEMA, result_schema=cls.RESULT_SCHEMA,
            parameter_variants=cls.PARAMETER_VARIANTS,
            input_format_variants=formats, result_formats=cls.RESULT_FORMATS,
            publication_types=cls.PUBLICATION_TYPES, contract_version=cls.CONTRACT_VERSION,
            task=cls.TASK, side_effect_class='read' if cls.READ_ONLY else cls.SIDE_EFFECT_CLASS,
            execution_kind='interactive' if cls.READ_ONLY else cls.EXECUTION_KIND,
            permissions=('read',) if cls.READ_ONLY else ('write',),
            description=cls.__doc__ or '', request_validator=cls.validate_parameters)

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

    def execute(self, obj, attributes):
        """Выбор только объявленного метода, без импорта имён из JSON."""
        formats = self.INPUT_FORMATS.get(type(obj).__name__.lower(), ())
        if formats and getattr(obj, 'format_id', None) not in formats:
            raise PlannerError('TASK_INPUT_UNSUPPORTED', 'Шаг не поддерживает этот формат данных', task=self.TASK)
        handler = getattr(self, 'run_' + type(obj).__name__.lower(), None)
        if handler is None:
            raise PlannerError('TASK_INPUT_UNSUPPORTED', 'Шаг не поддерживает этот тип входа', task=self.TASK)
        return handler(obj, attributes)

    def keep(self, entity):
        """Сохранение результата через общую версионируемую границу приложения."""
        if self.READ_ONLY:
            raise PlannerError('TASK_READ_ONLY', 'Представление не сохраняет новые результаты')
        from mission_planner.app.results import keep_result
        return keep_result(self.planner, entity, namespace=self.TASK)

    def engine(self, kind, scenario):
        """Физику выбирает профиль эксперимента по общему реестру движков."""
        return self.planner.registry.resolve(kind, scenario)
