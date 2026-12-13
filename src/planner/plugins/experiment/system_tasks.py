"""Представление общего состава через существующий MSB run_task."""
from copy import deepcopy
from typing import ClassVar

from planner.runtime.system.inputs import describe_system_input
from planner.runtime.system.programs import compile_system_program
from planner.domain import DataProduct, ExperimentIntent, PipelineDefinition, PlanEvaluation
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, read_system, system_view
from planner.plugins.experiment.design.bindings import BINDINGS_FORMAT, bind_system, read_bound_system
from planner.plugins.experiment.system_search_tasks import (
    OptimizeExperimentSystem,
    SelectExperimentDesign,
)
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask


class InspectExperimentSystem(ScenarioTask):
    """Прочитать состав, размещение приборов и общие носители без запуска моделей."""

    TASK = 'inspect_experiment_system'
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (SYSTEM_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('EXPERIMENT_SYSTEM_INVALID', 'Просмотр использует сохранённый состав без новых параметров')
        value = read_system(self.planner.materialize(obj))
        report = system_view(value)
        items = {item.name: item for item in self.planner.project.get_items()}
        references = []
        for section in ('components', 'connections'):
            for item in value[section]:
                name = item.get('input_ref')
                if name is not None:
                    references.append({'section': section, 'id': item['id'], 'name': name,
                                       'present': name in items,
                                       'type': type(items[name]).__name__ if name in items else None})
        for binding in value.get('model_bindings', []):
            name = binding['input_ref']
            references.append({'section': 'model_bindings', 'id': binding['component_id'],
                               'object_id': binding['object_id'], 'name': name, 'present': name in items,
                               'type': type(items[name]).__name__ if name in items else None})
        name = value.get('workflow_ref')
        if name is not None:
            references.append({'section': 'workflow', 'name': name,
                'present': isinstance(items.get(name), PipelineDefinition),
                'type': type(items[name]).__name__ if name in items else None})
        report['project_references'] = references
        report['model_inputs_checked'] = False
        return report


class InspectSystemInput(ScenarioTask):
    """Показать объекты подготовленного входа без вызова его физической модели."""

    TASK = 'inspect_system_input'
    PARAMETERS_SCHEMA = object_schema({'adapter': {'type': ['string', 'null'], 'minLength': 1}})
    RESULT_TYPES = (dict,)
    READ_ONLY = True

    def _describe(self, obj, attributes):
        if set(attributes) - {'adapter'}:
            raise PlannerError('SYSTEM_BINDING_INVALID', 'Допустим только явный выбор описателя')
        return describe_system_input(self.planner.registry.application_plugins(),
            self.planner.materialize(obj), adapter_id=attributes.get('adapter'))

    def run_experimentintent(self, obj, attributes):
        return self._describe(obj, attributes)

    def run_dataproduct(self, obj, attributes):
        return self._describe(obj, attributes)


class BindExperimentSystem(ScenarioTask):
    """Проверить и закрепить входы моделей."""

    TASK = 'bind_experiment_system'
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (BINDINGS_FORMAT,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (SYSTEM_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('SYSTEM_BINDING_INVALID', 'Привязки задаются в сохраняемом составе')
        return self.keep(bind_system(self.planner, obj))


class InspectSystemBindings(ScenarioTask):
    """Прочитать закреплённые входы и неподключённые роли без физического расчёта."""

    TASK = 'inspect_system_bindings'
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (BINDINGS_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('SYSTEM_BINDING_INVALID', 'Просмотр использует сохранённую привязку')
        value = read_bound_system(self.planner.materialize(obj))
        return {key: deepcopy(value[key]) for key in
                ('system_name', 'assignments', 'missing_roles', 'bindings_complete',
                 'unclaimed_model_objects', 'stateful_inputs', 'reference_inputs',
                 'physical_inputs_checked', 'execution_checked')}


class CompileExperimentSystem(ScenarioTask):
    """Подготовить расчётную программу эксперимента."""

    TASK = 'compile_experiment_system'
    RESULT_TYPES = (ExperimentIntent,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (BINDINGS_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Программа берётся из закреплённого состава')
        return self.keep(compile_system_program(self.planner, obj))


class EvaluateExperimentSystem(ScenarioTask):
    """Рассчитать программу эксперимента."""

    TASK = 'evaluate_experiment_system'
    PARAMETERS_SCHEMA = object_schema({'repair_limit': {'type': 'integer', 'minimum': 0, 'maximum': 100}})
    RESULT_TYPES = (PlanEvaluation,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (SYSTEM_FORMAT, BINDINGS_FORMAT)}

    def run_dataproduct(self, obj, attributes):
        if set(attributes) - {'repair_limit'}:
            raise PlannerError('SYSTEM_PROGRAM_INVALID', 'Допустим только бюджет исправления расписания')
        limit = attributes.get('repair_limit', 3)
        if type(limit) is not int or not 0 <= limit <= 100:
            raise PlannerError('REPAIR_LIMIT_INVALID', 'Бюджет исправления должен быть целым в [0,100]')
        bound = self.planner.run_task(obj, task='bind_experiment_system') if obj.format_id == SYSTEM_FORMAT else obj
        intent = self.planner.run_task(bound, task='compile_experiment_system')
        evaluation = self.planner.evaluate(intent, repair_limit=limit)
        from planner.runtime.system.workflow import process_result
        data = read_bound_system(self.planner.materialize(bound), require_complete=True)
        return process_result(self.planner, data, evaluation)


TASKS = (InspectExperimentSystem, InspectSystemInput, BindExperimentSystem, InspectSystemBindings,
         CompileExperimentSystem, EvaluateExperimentSystem, OptimizeExperimentSystem, SelectExperimentDesign)
