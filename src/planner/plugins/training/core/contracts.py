"""Public training contracts, independent of the installed model architecture.

Algorithms remain in their providers. The shared MSB catalogue consumes the
same signatures for dataset generation, training, inference and admission.
"""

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
from planner.ports.operation import OperationDescriptor, object_schema


def operation_contracts(*, provider_id='asc-mission-planner', provider_version=__version__):
    """Describe each existing training verb, including the shared external L5 overload."""
    integer, boolean, mapping, array = {'type': 'integer'}, {'type': 'boolean'}, {'type': 'object'}, {'type': 'array'}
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
        declare('solve_teacher', TrainingInstances, TeacherPlans,
                {'restarts': integer, 'physical_checks': boolean}, ('restarts',)),
        declare('perturb_plans', TeacherPlans, TeacherPlans,
                {'per_plan': integer, 'seed': integer, 'move_slots': integer}, ('per_plan', 'seed', 'move_slots')),
        declare('select_simulation_batch', TeacherPlans, TeacherPlans,
                {'max_rollouts': integer, 'per_instance': integer, 'sampling_mix': {'type': ['object', 'null']}},
                ('max_rollouts', 'per_instance')),
        declare('simulate_training', TeacherPlans, TeacherPlans, {'workers': integer, 'diagnostic_every': integer}),
        declare('run_science_generator', TeacherPlans, TeacherPlans, {'enabled': boolean, 'workers': integer}),
        declare('build_dataset', TeacherPlans, DatasetManifest, {'max_pairs_per_instance': integer}),
        declare('dataset', ScenarioGeneratorConfig, DatasetManifest),
        declare('train', (ExperimentIntent, DatasetManifest), TrainingRun,
                {'module': {'type': ['string', 'null']}, 'parameters': {'type': ['object', 'null']}, 'resume': boolean,
                 'training_data': reference, 'initial_model': reference},
                parameter_variants={'DatasetManifest': object_schema({'configuration': mapping}, required=('configuration',))}),
        declare('register_model', TrainingRun, ModelRegistryEntry,
                {'benchmark': reference, 'benchmarks': array}),
        declare('propose', ExperimentIntent, (PlanEvaluation, OptimizationResult, ScheduleCandidate, DataProduct),
                {'request': mapping, 'model_entry': reference, 'training_run': reference, 'configuration': mapping, 'sandbox': boolean}),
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
