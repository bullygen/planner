"""Представление общего состава через существующий MSB run_task."""
from planner.runtime.system.inputs import adapters, describe_input
from planner.runtime.system.programs import compile_system_program
from planner.domain import DataProduct, ExperimentIntent, PipelineDefinition, PlanEvaluation
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, _system_data, system_view
from planner.plugins.experiment.design.bindings import BINDINGS_FORMAT, bind_system, read_bound_system
from planner.plugins.experiment.system_search_tasks import (
    OptimizeExperimentSystem,
    SelectExperimentDesign,
)
from planner.ports.operation import object_schema
from planner.ports.schema import checked_repair_limit
from planner.ports.tasks import project_task


@project_task('inspect_experiment_system', (DataProduct,), (dict,), read_only=True,
    input_format_variants={'DataProduct': (SYSTEM_FORMAT,)})
def InspectExperimentSystem(context, obj, attributes):
    """Прочитать состав, размещение приборов и общие носители без запуска моделей."""
    value = _system_data(context.planner.materialize(obj))
    report = system_view(value)

    def reference(section, name, **fields):
        item = context.planner.project.get_item(name)
        present = isinstance(item, PipelineDefinition) if section == 'workflow' else item is not None
        return {'section': section, **fields, 'name': name, 'present': present,
                'type': type(item).__name__ if item is not None else None}

    references = [reference(section, item['input_ref'], id=item['id'])
                  for section in ('components', 'connections') for item in value[section]
                  if item.get('input_ref') is not None]
    references.extend(reference('model_bindings', row['input_ref'], id=row['component_id'],
                                object_id=row['object_id']) for row in value.get('model_bindings', []))
    if value.get('workflow_ref') is not None:
        references.append(reference('workflow', value['workflow_ref']))
    report['project_references'] = references
    report['model_inputs_checked'] = False
    return report


@project_task('inspect_system_input', (ExperimentIntent, DataProduct), (dict,), read_only=True,
    parameters_schema=object_schema({'adapter': {'type': ['string', 'null'], 'minLength': 1}}))
def InspectSystemInput(context, obj, attributes):
    """Показать объекты подготовленного входа без вызова его физической модели."""
    available = adapters(context.planner.registry.application_plugins())
    return describe_input(available, context.planner.materialize(obj), attributes.get('adapter'))


@project_task('bind_experiment_system', (DataProduct,), (DataProduct,),
    result_formats=(BINDINGS_FORMAT,),
    input_format_variants={'DataProduct': (SYSTEM_FORMAT,)})
def BindExperimentSystem(context, obj, attributes):
    """Проверить и закрепить входы моделей."""
    return context.keep(bind_system(context.planner, obj))


@project_task('inspect_system_bindings', (DataProduct,), (dict,), read_only=True,
    input_format_variants={'DataProduct': (BINDINGS_FORMAT,)})
def InspectSystemBindings(context, obj, attributes):
    """Прочитать закреплённые входы и неподключённые роли без физического расчёта."""
    value = read_bound_system(context.planner.materialize(obj))
    return {key: value[key] for key in
            ('system_name', 'assignments', 'missing_roles', 'bindings_complete',
             'unclaimed_model_objects', 'stateful_inputs', 'reference_inputs',
             'physical_inputs_checked', 'execution_checked')}


@project_task('compile_experiment_system', (DataProduct,), (ExperimentIntent,),
    input_format_variants={'DataProduct': (BINDINGS_FORMAT,)})
def CompileExperimentSystem(context, obj, attributes):
    """Подготовить расчётную программу эксперимента."""
    return context.keep(compile_system_program(context.planner, obj))


@project_task('evaluate_experiment_system', (DataProduct,), (PlanEvaluation,),
    parameters_schema=object_schema({'repair_limit': {'type': 'integer', 'minimum': 0, 'maximum': 100}}),
    input_format_variants={'DataProduct': (SYSTEM_FORMAT, BINDINGS_FORMAT)})
def EvaluateExperimentSystem(context, obj, attributes):
    """Рассчитать программу эксперимента."""
    limit = checked_repair_limit(attributes.get('repair_limit', 3))
    bound = context.planner.run_task(obj, task='bind_experiment_system') if obj.format_id == SYSTEM_FORMAT else obj
    intent = context.planner.run_task(bound, task='compile_experiment_system')
    evaluation = context.planner.evaluate(intent, repair_limit=limit)
    from planner.runtime.system.workflow import process_result
    data = read_bound_system(context.planner.materialize(bound), require_complete=True)
    return process_result(context.planner, data, evaluation)


TASKS = (InspectExperimentSystem, InspectSystemInput, BindExperimentSystem, InspectSystemBindings,
         CompileExperimentSystem, EvaluateExperimentSystem, OptimizeExperimentSystem, SelectExperimentDesign)
