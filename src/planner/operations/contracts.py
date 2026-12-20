"""Declared contracts of the shared planning verbs, independent of experiments.

Scientific admissibility remains in the existing engines/checkers. These schemas
describe control parameters and reuse their preflight checks; they do not infer
parameters from MSB's informational ``accepts`` catalogue.
"""

from planner.runtime import __version__
from planner.domain import (
    ConstraintCoverageReport,
    DataProduct,
    EnsembleResult,
    ExperimentIntent,
    MissionProject,
    OptimizationResult,
    PipelineDefinition,
    PlanEvaluation,
    PlanNode,
    ScheduleCandidate,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
)
from planner.errors import PlannerError
from planner.ports.schema import checked_repair_limit
from planner.ports.operation import OperationDescriptor, object_schema

TEXT = {'type': 'string', 'minLength': 1}
OBJECT = {'type': 'object'}
ARRAY = {'type': 'array'}
BOOLEAN = {'type': 'boolean'}
INTEGER = {'type': 'integer'}
NUMBER = {'type': 'number'}
SECONDS = {'type': 'number', 'minimum': 0, 'x-unit': 's'}
STRINGS = {'type': 'array', 'items': TEXT}
OPTIONAL_OBJECT = {'type': ['object', 'null']}
REPAIR_LIMIT = {'type': 'integer', 'minimum': 0, 'maximum': 100}
RUNTIME_INPUTS = {'type': ['object', 'null'], 'propertyNames': {'minLength': 1},
                  'additionalProperties': {'type': 'string', 'minLength': 1},
                  'x-error-code': '1101_RUNTIME_INPUTS_INVALID'}


SOLVER_METHOD = {'type': 'string', 'title': 'Алгоритм планировщика', 'oneOf': [
    {'const':'auto','title':'Автоматически'},
    {'const':'solve_gds','title':'Сетевой поиск GDS'},
    {'const':'greedy','title':'Жадный поиск'},
    {'const':'min_conflicts','title':'Минимизация конфликтов'}]}


def declare(name, input_type, result_type, properties=None, required=(), *, role='project',
            provider_id='asc-mission-planner', provider_version=__version__, execution_kind='interactive',
            side_effect_class='publish', permissions=None, **options):
    """A compact declaration, with schema defaults added only when part of the contract."""
    if permissions is None:
        permissions = ('read',) if side_effect_class == 'read' else ('write',)
    return OperationDescriptor(id=name, provider_id=provider_id, provider_version=provider_version,
        role=role, input_types=input_type if isinstance(input_type, tuple) else (input_type,),
        result_types=result_type if isinstance(result_type, tuple) else (result_type,),
        parameters_schema=object_schema(properties, required=required),
        execution_kind=execution_kind, side_effect_class=side_effect_class,
        permissions=permissions, **options)


def _engines(*kinds):
    """Check installed profile compatibility without constructing a schedule or running physics."""
    def validate(subject, attributes, context):
        if context is None:
            raise PlannerError('OPERATION_CONTEXT_REQUIRED', 'Для проверки вычислителей нужен реестр')
        snapshot = subject.schedule.snapshot if isinstance(subject, TwinRunResult) else subject.snapshot
        for kind in kinds:
            engine = context.registry.resolve(kind, snapshot)
            if kind == 'scheduler' and attributes.get('solver_method') not in (None, 'auto'):
                if attributes['solver_method'] not in engine.spec.capabilities.get('solver_methods', ()):
                    raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Выбранный L2 не поддерживает этот алгоритм')
            schema = engine.spec.capabilities.get('parameters_schema')
            if schema is not None:
                from planner.runtime.engines.function_context import _parameters, module_settings
                _parameters(schema, module_settings(snapshot, engine.spec.name, {}))
    return validate


def _evaluate(subject, attributes, context):
    """Same declared L2/L3/L4 selection as the existing evaluation operation."""
    limit = checked_repair_limit(attributes.get('repair_limit', 0))
    if isinstance(subject, ScheduleCandidate) and limit:
        raise PlannerError('REPAIR_LIMIT_INVALID', 'Для оценки готового плана отключите автоматический ремонт')
    _engines('scheduler', 'twin')(subject, attributes, context)
    from planner.operations.workflow import configured_science
    configured_science(context.registry, subject.snapshot)
    _robustness(subject, context)


def _robustness(subject, context):
    if subject.snapshot.config.get('robustness'):
        from planner.runtime.fidelity import validate_assessment
        validate_assessment(subject.snapshot, context.registry, subject.snapshot.config['robustness'])


def _assessment(subject, attributes, context):
    """Reuse the existing units, sampling and capability checks without evaluating samples."""
    from planner.runtime.fidelity import validate_assessment
    validate_assessment(subject.snapshot, context.registry, attributes)


def _optimize(subject, attributes, context):
    """Reuse the optimizer's request checker before the first candidate is evaluated."""
    from planner.runtime.engines.optimization import validate_optimizer_request
    engine = context.registry.resolve('outer', subject.snapshot)
    validate_optimizer_request(engine, attributes)
    _robustness(subject, context)


def planning_contracts():
    """The public planning surface; domain-specific providers add their own descriptors."""
    from msb_arch import Inspector

    from planner.domain import DOMAIN_TYPES, configurable_types
    from planner.operations.pipelines import validate_trainer, validate_worker
    reads = {name: {} for kind in DOMAIN_TYPES for name in dir(kind)
             if Inspector.reads(name) and callable(getattr(kind, name, None))}
    reads['name'] = TEXT
    return (
        declare('inspect', object, object, reads, role='inspection', side_effect_class='read', interfaces=('python', 'cli')),
        declare('catalogue', object, (dict, list), {'operation': {'type': ['string', 'null']},
                'acronyms': {'type': ['object', 'null']}, 'interpret': {'type': 'null'},
                'method': {'enum': ['order', 'model']}, 'names': STRINGS, 'of': {'type': ['string', 'null']},
                'roots': {'type': 'null'}}, side_effect_class='read', role='inspection', interfaces=('python', 'cli'),
                runtime_parameters={'interpret': callable,
                                    'roots': lambda value: isinstance(value, (tuple, list)) and all(isinstance(item, type) for item in value)}),
        declare('save', object, dict, {'path': TEXT, 'indent': {'type': ['integer', 'string', 'null']},
                                     'overwrite': BOOLEAN}, required=('path',), side_effect_class='external', interfaces=('python', 'cli')),
        declare('load', object, object, {'path': TEXT, 'kind': {'type': ['string', 'null']}}, required=('path',),
                side_effect_class='read', interfaces=('python', 'cli'), runtime_parameters={'kind': lambda value: isinstance(value, type)}),
        declare('run_task', object, object, {'task': TEXT}, required=('task',), role='workflow', execution_kind='worker'),
        declare('run_script', DataProduct, DataProduct, role='workflow', execution_kind='worker',
                input_formats=('aps-script-1.0',), result_formats=('aps-script-result-1.0',)),
        declare('run_pipeline', PipelineDefinition, DataProduct,
                {'bindings': {'type': 'object', 'additionalProperties': TEXT}}, role='workflow',
                execution_kind='worker', request_validator=validate_worker,
                result_formats=('pipeline-run-1.0',)),
        declare('run_training_pipeline', PipelineDefinition, DataProduct,
                {'bindings': {'type': 'object', 'additionalProperties': TEXT}}, role='workflow',
                execution_kind='trainer', request_validator=validate_trainer,
                result_formats=('pipeline-run-1.0',)),
        declare('configure', MissionProject, tuple(configurable_types().values()),
                {'entity': OBJECT, 'input_form': TEXT, 'workflow_revision': BOOLEAN}, required=('entity',), side_effect_class='edit'),
        declare('constraint_coverage', MissionProject, ConstraintCoverageReport,
                {'object_name': {'type': ['string', 'null']}, 'offset': {'type': 'integer', 'minimum': 0},
                 'page_size': {'type': 'integer', 'minimum': 1}}, side_effect_class='read'),
        declare('instantiate_routine', ExperimentIntent, ExperimentIntent,
                {'routine_name': TEXT, 'goal_name': TEXT, 'target_id': TEXT, 'parameters': OBJECT,
                 'windows': ARRAY, 'priority': NUMBER, 'optional': BOOLEAN},
                required=('routine_name', 'goal_name', 'target_id', 'parameters', 'windows'),
                execution_kind='worker'),
        declare('freeze', ScheduleCandidate, PlanNode,
                {'contract': OBJECT, 'action_ids': STRINGS, 'name': TEXT},
                required=('contract', 'action_ids', 'name')),
        declare('prepare', DataProduct, ExperimentIntent, role='workflow', execution_kind='worker',
                input_formats=('experiment-system-1.0',)),
        declare('schedule', ExperimentIntent, ScheduleCandidate, {'solver_method': SOLVER_METHOD}, role='L2', execution_kind='worker',
                request_validator=_engines('scheduler')),
        declare('check', ScheduleCandidate, ScheduleCandidate,
                {'inputs': RUNTIME_INPUTS, 'revalidate_block_configuration': BOOLEAN}, role='L2',
                execution_kind='worker', request_validator=_engines('scheduler')),
        declare('edit', ScheduleCandidate, ScheduleCandidate,
                {'changes': ARRAY}, required=('changes',)),
        declare('repair', ScheduleCandidate, ScheduleCandidate,
                {'feedback': OPTIONAL_OBJECT, 'solver_method': SOLVER_METHOD, 'window_s': {'type': 'array', 'items': SECONDS,
                                                          'minItems': 2, 'maxItems': 2},
                 'goal_ids': {'type': ['array', 'null'], 'items': TEXT}, 'quantum_s': SECONDS},
                role='L2', execution_kind='worker', request_validator=_engines('scheduler')),
        declare('simulate', ScheduleCandidate, TwinRunResult, {'seed': INTEGER, 'inputs': RUNTIME_INPUTS},
                role='L3', execution_kind='worker', request_validator=_engines('twin')),
        declare('synthesize', TwinRunResult, SyntheticDataset, {'seed': INTEGER},
                role='L4.generate', execution_kind='worker', request_validator=_engines('observation')),
        declare('infer', SyntheticDataset, ScienceEvaluation, role='L4.infer', execution_kind='worker',
                request_validator=_engines('science')),
        declare('evaluate', (ExperimentIntent, ScheduleCandidate), PlanEvaluation, {'repair_limit': REPAIR_LIMIT},
                role='workflow', execution_kind='worker', request_validator=_evaluate),
        declare('optimize', ExperimentIntent, OptimizationResult,
                {'mode': {'enum': ['pareto', 'extrema', 'sensitivity']}, 'variables': ARRAY,
                 'configurations': ARRAY, 'parameters': OBJECT},
                role='L1', execution_kind='worker', request_validator=_optimize),
        declare('assess', ScheduleCandidate, EnsembleResult,
                {'configuration': OBJECT, 'fidelity_policy': OBJECT}, required=('configuration',),
                role='assessment', execution_kind='worker', request_validator=_assessment),
        declare('reference_block', PlanNode, PlanNode, {'name': TEXT}),
        declare('fork_block', PlanNode, PlanNode, {'name': TEXT, 'mode': TEXT,
                'allowed_parameters': {'type': ['array', 'null'], 'items': TEXT},
                'parameter_bounds': OPTIONAL_OBJECT}),
        declare('edit_block', PlanNode, PlanNode, {'name': TEXT, 'changes': ARRAY}, required=('changes',)),
        declare('expand_block', PlanNode, PlanNode, {'name': TEXT}),
        declare('insert_block', ScheduleCandidate, ScheduleCandidate,
                {'block_name': TEXT, 'start_s': SECONDS, 'state': OBJECT, 'placement_id': {'type': ['string', 'null']},
                 'goal_mapping': OPTIONAL_OBJECT, 'recheck': BOOLEAN}, required=('block_name', 'start_s')),
        declare('move_block', ScheduleCandidate, ScheduleCandidate,
                {'placement_id': TEXT, 'start_s': SECONDS, 'state': OBJECT}, required=('placement_id', 'start_s')),
        declare('advance_horizon', ScheduleCandidate, ScheduleCandidate,
                {'past_until_s': SECONDS}, required=('past_until_s',)),
        declare('prepare_optimization', ScheduleCandidate, ExperimentIntent,
                {'name': TEXT, 'seed': {'type': ['integer', 'null']}}, execution_kind='worker'),
    )
