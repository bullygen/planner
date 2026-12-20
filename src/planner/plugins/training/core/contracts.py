"""Public training contracts, independent of the installed model architecture.

Algorithms remain in their providers. The shared MSB catalogue consumes the
same signatures for dataset generation, training, inference and admission.
"""

from typing import NamedTuple

from planner.runtime import __version__
from planner.domain import (
    BenchmarkRun,
    DataProduct,
    DatasetManifest,
    ExperimentIntent,
    ModelRegistryEntry,
    OptimizationResult,
    PlanEvaluation,
    ScenarioGeneratorConfig,
    ScheduleCandidate,
    TeacherPlans,
    TrainingInstances,
    TrainingRun,
)
from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor, object_schema


def validate_teacher(restarts, physical_checks=False):
    """JSON Schema accepts 1.0 as an integer, but restarts is a Python range bound."""
    if type(restarts) is not int or restarts < 1 or type(physical_checks) is not bool:
        raise PlannerError("TEACHER_CONFIG_INVALID", "Задайте положительное число teacher restarts и boolean physical_checks")


def _teacher_request(subject, attributes, context):
    options = subject.config.get('teacher') if isinstance(subject, ScenarioGeneratorConfig) else attributes
    if isinstance(options, dict) and 'restarts' in options:
        validate_teacher(options['restarts'], options.get('physical_checks', False))


class _Stage(NamedTuple):
    operation: str
    step: str
    properties: dict
    required: tuple = ()
    source: type = TeacherPlans
    result: type = TeacherPlans


_INT = {'type': 'integer'}
_BOOL = {'type': 'boolean'}
DATASET_STAGES = {
    'teacher': _Stage('solve_teacher', 'teacher', {'restarts': _INT, 'physical_checks': _BOOL},
                      ('restarts',), source=TrainingInstances),
    'perturbations': _Stage('perturb_plans', 'perturbed', {'per_plan': _INT, 'seed': _INT, 'move_slots': _INT},
                            ('per_plan', 'seed', 'move_slots')),
    'selection': _Stage('select_simulation_batch', 'selected',
                        {'max_rollouts': _INT, 'per_instance': _INT, 'sampling_mix': {'type': ['object', 'null']}},
                        ('max_rollouts', 'per_instance')),
    'simulation': _Stage('simulate_training', 'simulated', {'workers': _INT, 'diagnostic_every': _INT}),
    'science': _Stage('run_science_generator', 'evaluated', {'enabled': _BOOL, 'workers': _INT}),
    'dataset': _Stage('build_dataset', 'dataset', {'max_pairs_per_instance': _INT}, result=DatasetManifest),
}


def _validate_training(subject, attributes, context):
    """Check the selected external L5 before enqueue, without starting training or opening weights."""
    if not isinstance(subject, ExperimentIntent):
        return
    from planner.plugins.training.core.external import selected_trainer
    from planner.runtime.engines.function_context import _parameters, module_settings

    if context is None:
        raise PlannerError('OPERATION_CONTEXT_REQUIRED', 'Для проверки вычислителей нужен реестр')
    module = attributes.get('module')
    if not module and not isinstance(subject.scenario.config.get('training_module', ''), str):
        raise PlannerError('MODULE_INVALID', 'Укажите имя обучающего модуля')
    engine = selected_trainer(context, subject, module)
    if subject.scenario.scenario not in engine.spec.scenarios:
        raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Модуль не поддерживает эту задачу',
                           kind='training', plugin_id=engine.spec.plugin_id, scenario=subject.scenario.scenario)
    schema = engine.spec.capabilities.get('parameters_schema')
    if schema is not None:
        settings = module_settings(subject.scenario, engine.spec.plugin_id, attributes.get('parameters') or {})
        _parameters(schema, settings)


def operation_contracts(*, provider_id='asc-mission-planner', provider_version=__version__):
    """Describe each existing training verb, including the shared external L5 overload."""
    mapping, array = {'type': 'object'}, {'type': 'array'}
    reference = {'type': ['string', 'object']}

    def declare(name, source, result, properties=None, required=(), **options):
        return OperationDescriptor(id=name, provider_id=provider_id, provider_version=provider_version, role='training',
            input_types=source if isinstance(source, tuple) else (source,),
            result_types=result if isinstance(result, tuple) else (result,),
            parameters_schema=object_schema(properties, required=required),
            execution_kind='worker' if name == 'propose' else 'trainer',
            permissions=('admin',) if name == 'promote_model' else ('write',), **options)

    return (
        declare('generate_training_instances', ScenarioGeneratorConfig, TrainingInstances),
        *(declare(stage.operation, stage.source, stage.result, stage.properties, stage.required,
                  request_validator=_teacher_request if section == 'teacher' else None)
          for section, stage in DATASET_STAGES.items()),
        declare('dataset', ScenarioGeneratorConfig, DatasetManifest, request_validator=_teacher_request),
        declare('train', (ExperimentIntent, DatasetManifest), TrainingRun,
                {'module': {'type': ['string', 'null']}, 'parameters': {'type': ['object', 'null']}, 'resume': _BOOL,
                 'training_data': reference, 'initial_model': reference},
                request_validator=_validate_training,
                parameter_variants={'DatasetManifest': object_schema({'configuration': mapping}, required=('configuration',))}),
        declare('register_model', TrainingRun, ModelRegistryEntry,
                {'benchmark': reference, 'benchmarks': array}),
        declare('propose', ExperimentIntent, (PlanEvaluation, OptimizationResult, ScheduleCandidate, DataProduct),
                {'request': mapping, 'model_entry': reference, 'training_run': reference, 'configuration': mapping, 'sandbox': _BOOL}),
        declare('benchmark', (TrainingRun, ModelRegistryEntry), BenchmarkRun,
                {'dataset': reference, 'configuration': mapping}, ('dataset', 'configuration')),
        declare('promote_model', ModelRegistryEntry, ModelRegistryEntry,
                {'state': {'enum': ['VALIDATED', 'REJECTED', 'PRODUCTION', 'RETIRED']},
                 'benchmark': reference, 'benchmarks': array}, ('state',)),
        declare('collect_model_plans', TrainingInstances, TeacherPlans,
                {'models': array, 'configuration': mapping}, ('models', 'configuration')),
        declare('merge_datasets', DatasetManifest, DatasetManifest, {'delta': reference}, ('delta',)),
        declare('dataset_aggregation', DatasetManifest, DatasetManifest,
                {'simulation': mapping, 'science': mapping, 'dataset': mapping, 'instances': {'type': 'string'},
                 'models': array, 'configuration': mapping}, ('simulation', 'instances', 'models', 'configuration')),
    )
