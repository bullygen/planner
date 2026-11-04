"""Одинаковый интерфейс шагов сценария: данные и контекст, без новых MSB операций."""

from mission_planner.errors import PlannerError


class ScenarioTask:
    """Доверенная реализация шага; методы run_<тип> задают поддерживаемые входы."""

    TASK = ''
    READ_ONLY = False
    EXECUTION_KIND = 'worker'
    """Очередь и бюджет вычислительного шага: worker или trainer; задаёт плагин."""
    INPUT_FORMATS = {}

    @classmethod
    def submission_budget(cls, obj, attributes):
        """Optional fixed budget read from the immutable input before enqueue.

        Return None for ordinary tasks. A declared budget is authoritative:
        conflicting caller overrides are rejected rather than silently changed.
        """
        return None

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
