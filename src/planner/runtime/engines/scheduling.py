"""Выбор L2, проверка его интерфейса и безопасная передача объектов проекта."""
import inspect

from planner.domain import EngineSpec
from planner.errors import PlannerError


def scheduler_contract(engine):
    """Проверить методы и объявленные возможности без запуска алгоритма."""
    capabilities = engine.spec.capabilities
    calls = {'plan': ((None,), {}), 'repair': ((None, None), {}),
             'check': ((None,), {'twin': None, 'revalidate_block_configuration': False})}
    for flag in ('physical_checks', 'global_repair', 'local_window', 'local_quantum', 'block_configuration_revalidation'):
        if flag in capabilities and type(capabilities[flag]) is not bool:
            raise PlannerError('SCHEDULER_CONTRACT_INVALID', 'Возможность должна быть bool', capability=flag)
    if capabilities.get('physical_checks'):
        calls['with_twin'] = ((None,), {})
    if capabilities.get('local_quantum') and not capabilities.get('local_window'):
        raise PlannerError('SCHEDULER_CONTRACT_INVALID', 'local_quantum требует local_window')
    if capabilities.get('local_window'):
        calls['repair'][1].update(window_s=[0., 1.], goal_ids=None)
    if capabilities.get('local_quantum'):
        calls['repair'][1]['quantum_s'] = 1.
    for name, (args, kwargs) in calls.items():
        method = getattr(engine, name, None)
        if not callable(method):
            raise PlannerError('SCHEDULER_CONTRACT_INVALID', 'Отсутствует метод L2', method=name)
        try:
            inspect.signature(method).bind(*args, **kwargs)
        except (TypeError, ValueError) as error:
            raise PlannerError('SCHEDULER_CONTRACT_INVALID', 'Метод не принимает общий интерфейс', method=name) from error


def run_scheduler(engine, operation, source, *args, **options):
    """Вызывать L2 на копии и проверять ответ до включения в проект.

    Проверяется контракт данных, а не научная достоверность чужого алгоритма.
    Независимую физическую проверку реализует check выбранного адаптера.
    """
    from planner.domain.plans.scheduling import checked_schedule_result
    if operation not in {'plan', 'check', 'repair'}:
        raise PlannerError('SCHEDULER_OPERATION_INVALID', 'Неизвестная операция L2')
    from planner.domain.mission.program_origin import validate_program_origin
    validate_program_origin(source)
    scheduler_contract(engine)
    task = source.clone()
    derived = getattr(engine, 'derived_goals', None)
    replaceable = derived(task) if callable(derived) and operation != 'check' else set()
    durations = dict(args[0].realized_durations) if operation == 'repair' else {}
    result = getattr(engine, operation)(task, *args, **options)
    windows = getattr(engine, 'planning_windows', ()) if operation == 'plan' else ()
    return checked_schedule_result(result, source, operation=operation, windows=windows,
        derived=replaceable, durations=durations,
        revalidate_block_configuration=options.get('revalidate_block_configuration', False))


def planning_engine(planner, scenario, *, method=None):
    """Use the same method selection for an initial schedule and a repair."""
    engine = selected_scheduler(planner.registry, scenario)
    if method is None or method == 'auto':
        return engine
    if method not in engine.spec.capabilities.get('solver_methods', ()):
        raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Этот планировщик не предоставляет выбранный алгоритм', method=method)
    return engine.with_solver_method(method)


def selected_scheduler(registry, scenario):
    return scheduler_binding(registry, scenario)[0]


def scheduler_binding(registry, scenario, *, inputs=None):
    """Bind L2 once. A check also needs the selected L3 and the input identities."""
    from planner.runtime.runs.runtime_inputs import bind_inputs

    engine = registry.resolve('scheduler', scenario)
    physical = engine.spec.capabilities.get('physical_checks')
    if physical is False:
        if inputs:
            raise PlannerError('RUNTIME_INPUTS_UNSUPPORTED', 'Дополнительные входы требуют физической проверки выбранной моделью')
        return engine, None, {}
    binder = getattr(engine, 'with_twin', None)
    if not callable(binder):
        if physical or inputs:
            raise PlannerError('SCHEDULER_BINDING_REQUIRED',
                               'Физический планировщик должен принимать выбранный L3 через with_twin')
        twin = registry.resolve('twin', scenario) if inputs is not None else None
        return engine, twin, {}
    twin, identities = bind_inputs(registry.resolve('twin', scenario), inputs)
    bound = binder(twin)
    spec = getattr(bound, 'spec', None)
    if (bound is engine or not isinstance(spec, EngineSpec)
            or spec.kind != engine.spec.kind or spec.plugin_id != engine.spec.plugin_id
            or scenario.scenario not in spec.scenarios):
        raise PlannerError('SCHEDULER_BINDING_INVALID',
                           'with_twin должен вернуть отдельный экземпляр того же планировщика')
    return bound, twin, identities


def check_candidate(registry, candidate, inputs, **options):
    """Check user and external proposals with the very model bound to the scheduler."""
    from planner.runtime.runs.runtime_inputs import check_inputs, input_provenance

    engine, twin, identities = scheduler_binding(registry, candidate.scenario, inputs=inputs)
    result = run_scheduler(engine, 'check', candidate, twin=twin, **options)
    check_inputs(inputs, identities)
    if inputs:
        result.diagnostics['runtime_inputs'] = input_provenance(inputs, identities)
    return result
