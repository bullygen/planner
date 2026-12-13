"""Одинаковая функция (input, context) поверх стандартных операций MSB L1–L5.

Здесь только оформление вызовов. Физику, преобразование входов библиотеки
и смысл результата задаёт пользовательская функция.
"""
import inspect
from collections.abc import Callable
from copy import copy, deepcopy
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path

from jsonschema import Draft202012Validator, SchemaError

from planner.domain import ScheduleCandidate
from planner.domain.simulation.dynamics import checked_twin_result
from planner.domain.plans import intent_from_schedule, require_checked, schedule_hash
from planner.errors import PlannerError
from planner.ports.execution.measurements import measured_engine_adapter
from planner.runtime.engines.function_context import (
    LEVELS,
    FunctionEngine,
    _parameters,
    module_settings,
)
from planner.runtime.engines.function_context import Context as Context
from planner.runtime.engines.function_context import OracleQuery as OracleQuery
from planner.runtime.engines.implementation import _function_identity
from planner.storage.local_project_store import digest

EMPTY_PARAMETERS = {'type': 'object', 'properties': {}, 'additionalProperties': False}


@dataclass(frozen=True)
class Module:
    """Объявление функции, предметных областей и необязательных параметров.

    run(input, context) — единственная обязательная пользовательская функция.
    oracle(query, context) переводит запрос произвольного L2 в пробу L3.
    forecast=True разрешает тому же run обрабатывать неполную программу L3;
    функция различает режимы через context.operation.
    Для L5 run обучает, predict(input, context) применяет сохранённую модель.
    """
    name: str
    level: str
    run: Callable
    scenarios: tuple[str, ...]
    parameters: dict = field(default_factory=lambda: deepcopy(EMPTY_PARAMETERS))
    version: str = '1.0'
    packages: tuple[str, ...] = ()
    oracle: Callable | None = None
    forecast: bool = False
    data_schema: dict | None = None
    observation_kinds: tuple[str, ...] = ()
    modes: tuple[str, ...] = ('pareto',)
    predict: Callable | None = None
    runtime_inputs: bool = False
    condition_sources: tuple[str, ...] = ()
    """Источники состояния L3 с подтверждением проверки и отсечкой прогноза при срабатывании."""
    instrument_selection: bool = False
    """L4.generate принимает явный instrument_selection и возвращает данные только этого прибора."""
    compatible_weight_sources: tuple[str, ...] = ()
    """SHA-256 прежних файлов модуля L5, для которых проверено чтение готовых весов."""

    def __post_init__(self):
        if (not isinstance(self.name, str) or not self.name.strip() or self.level not in LEVELS
                or not callable(self.run) or not self.scenarios
                or any(not isinstance(name, str) or not name for name in self.scenarios)):
            raise PlannerError('MODULE_INVALID', 'Нужны имя, уровень и поддерживаемые сценарии')
        if self.oracle is not None and self.level != 'L2' or self.forecast and self.level != 'L3':
            raise PlannerError('MODULE_INVALID', 'oracle относится к L2, forecast — к L3')
        if type(self.runtime_inputs) is not bool or self.runtime_inputs and self.level != 'L3':
            raise PlannerError('MODULE_INVALID', 'Дополнительные входы сейчас объявляются у L3 через runtime_inputs=True')
        if type(self.instrument_selection) is not bool or self.instrument_selection and self.level != 'L4.generate':
            raise PlannerError('MODULE_INVALID', 'Выбор прибора относится к L4.generate')
        if (not isinstance(self.condition_sources, tuple) or self.condition_sources and self.level != 'L3'
                or any(not isinstance(name, str) or not name for name in self.condition_sources)
                or len(set(self.condition_sources)) != len(self.condition_sources)):
            raise PlannerError('MODULE_INVALID', 'Источники условий задаются уникальными именами у L3')
        if (self.level == 'L5' and self.predict is None) or (self.predict is not None and self.level != 'L5'):
            raise PlannerError('MODULE_INVALID', 'Для L5 нужна функция predict(input, context)')
        if self.compatible_weight_sources and (
                self.level != 'L5' or getattr(self.run, '__module__', None) != getattr(self.predict, '__module__', None)
                or not isinstance(self.compatible_weight_sources, tuple)
                or any(not isinstance(s, str) or len(s) != 64 or set(s) - set('0123456789abcdef')
                       for s in self.compatible_weight_sources)):
            raise PlannerError('MODULE_INVALID', 'Для совместимых весов укажите SHA-256 исходных файлов модуля L5')
        if self.level == 'L1' and (not self.modes or set(self.modes) - {'pareto', 'extrema', 'sensitivity'}):
            raise PlannerError('MODULE_INVALID', 'Укажите поддерживаемые режимы L1')
        for function in (self.run, self.oracle, self.predict):
            if function is None:
                continue
            if not callable(function) or inspect.iscoroutinefunction(function):
                raise PlannerError('MODULE_FUNCTION_INVALID', 'Нужна обычная синхронная Python-функция')
            try:
                inspect.signature(function).bind(None, None)
            except (TypeError, ValueError) as error:
                raise PlannerError('MODULE_FUNCTION_INVALID', 'Функция принимает (input, context)') from error
        if not isinstance(self.parameters, dict) or self.parameters.get('type') != 'object':
            raise PlannerError('MODULE_PARAMETERS_INVALID', 'Параметры описываются JSON object schema')
        try:
            Draft202012Validator.check_schema(self.parameters)
        except SchemaError as error:
            raise PlannerError('MODULE_PARAMETERS_INVALID', 'Неверная схема параметров') from error

    def use(self, intent, **parameters):
        """Выбрать модуль для опыта и проверить его настройки до изменения входа."""
        scene = intent.scenario
        if scene.scenario not in self.scenarios:
            raise PlannerError('MODULE_SCENARIO_UNSUPPORTED', 'Модуль не поддерживает этот тип опыта',
                               module=self.name, scenario=scene.scenario)
        settings = module_settings(scene, self.name, deepcopy(parameters))
        _parameters(self.parameters, settings)
        if self.level == 'L5':
            scene.config['training_module'] = self.name
        else:
            field, _ = LEVELS[self.level]
            setattr(scene.profile, field, self.name)
        if parameters:
            scene.config.setdefault('module_parameters', {})[self.name] = settings

    def implementation(self):
        """Происхождение функции; для библиотек используются версии установленных пакетов."""
        identity = {'run': _function_identity(self.run),
                'oracle': _function_identity(self.oracle) if self.oracle is not None else None,
                'packages': {name: metadata.version(name) for name in self.packages}}
        if self.predict is not None:
            identity['predict'] = _function_identity(self.predict)
        if self.runtime_inputs:
            identity['runtime_inputs'] = True
        if self.condition_sources:
            identity['condition_sources'] = list(self.condition_sources)
        if self.instrument_selection:
            identity['instrument_selection'] = True
        return identity

    def engine(self, *, context=None):
        """Создать обычный движок существующего реестра и операций MSB."""
        if self.level == 'L1':
            return FunctionOptimizer(self, context)
        if self.level == 'L5':
            from planner.plugins.training.core.external import FunctionTrainer
            return FunctionTrainer(self)
        return {'L2': FunctionScheduler, 'L3': FunctionTwin,
                'L4.generate': FunctionObserver, 'L4.infer': FunctionScience}[self.level](self)


class FunctionScheduler(FunctionEngine):
    def __init__(self, module):
        super().__init__(module)
        self.twin = None
        self.spec.capabilities.update(physical_checks=True, repair=True, oracle=module.oracle is not None)

    def with_twin(self, twin):
        bound = copy(self)
        bound.twin = twin
        return bound

    def _plan(self, intent, operation, **inputs):
        context = self.context(intent, operation, **inputs)
        candidate = self.module.run(intent, context)
        context.check()
        if isinstance(candidate, (list, tuple)):
            candidate = context.schedule(candidate)
        if not isinstance(candidate, ScheduleCandidate):
            raise PlannerError('SCHEDULER_RESULT_INVALID', 'Функция L2 возвращает действия или ScheduleCandidate')
        proposed, original = candidate.scenario.to_dict(), intent.scenario.to_dict()
        for scene in (proposed, original):
            scene['config'] = {key: value for key, value in scene['config'].items() if key != 'locked_actions'}
        if proposed != original:
            raise PlannerError('SCHEDULER_CONTEXT_CHANGED', 'L2 должен решать исходную физическую задачу')
        fixed = {item['name']: deepcopy(item) for item in intent.scenario.config.get('locked_actions', [])}
        for action in context.fixed_actions:
            if action.name in fixed and fixed[action.name] != action.to_dict():
                raise PlannerError('LOCKED_PLAN', 'Противоречащие записи защищённого действия')
            fixed[action.name] = action.to_dict()
        candidate.scenario.config['locked_actions'] = list(fixed.values())
        given = candidate.goals.get_items()
        by_name = {item.name: item for item in given}
        if len(by_name) != len(given):
            raise PlannerError('SCHEDULER_GOALS_CHANGED', 'Цели не должны повторяться')
        for goal in intent.goals.get_items():
            if goal.name not in by_name or by_name[goal.name].to_dict() != goal.to_dict():
                raise PlannerError('SCHEDULER_GOALS_CHANGED', 'L2 не должен удалять или менять исходные цели')
        if candidate.status in {'TIMEOUT', 'PARTIAL', 'INFEASIBLE'}:
            checked = candidate.clone()
            checked.checked_hash = None
        else:
            checked = self.check(candidate, twin=self.twin)
        checked.diagnostics['module'] = {'id': self.module.name, 'oracle_calls': context.oracle_calls,
            'oracle_model_calls': context.model_calls, 'parameters': context.parameters}
        return checked

    def plan(self, intent):
        return self._plan(intent, 'plan')

    def repair(self, schedule, feedback):
        result = self._plan(intent_from_schedule(schedule, name='module-repair'), 'repair', feedback=feedback)
        result.parent_ref = schedule.name
        result.diagnostics['repair_feedback_codes'] = [item.code for item in feedback.violations]
        return result

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        from planner.plugins.scheduler.checker import check_schedule
        if dynamics and twin is None:
            raise PlannerError('TWIN_REQUIRED', 'Нужен выбранный цифровой двойник')
        return check_schedule(schedule, dynamics=dynamics, twin=twin,
                              revalidate_block_configuration=revalidate_block_configuration)


class FunctionTwin(FunctionEngine):
    def __init__(self, module):
        super().__init__(module)
        self.spec.capabilities['planning_prefix'] = module.forecast
        self.spec.capabilities['runtime_inputs'] = module.runtime_inputs
        if module.condition_sources:
            self.spec.capabilities.update(routine_conditions=True, routine_abort='forecast_cut',
                                          routine_state_sources=list(module.condition_sources))
        self.runtime_inputs = {}

    def with_inputs(self, inputs):
        if not self.module.runtime_inputs:
            raise PlannerError('RUNTIME_INPUTS_UNSUPPORTED', 'Объявите runtime_inputs=True у модуля L3')
        result=copy(self)
        result.runtime_inputs=dict(inputs)
        return result

    @measured_engine_adapter('l3_simulator_calls')
    def simulate_nominal(self, schedule, seed=42):
        require_checked(schedule)
        return self.module.run(schedule, self.context(schedule, 'simulate', seed=seed,
            **({'runtime_inputs':self.runtime_inputs} if self.module.runtime_inputs else {})))

    def forecast_prefix(self, schedule, seed=42):
        if not self.module.forecast:
            raise PlannerError('TWIN_FORECAST_UNSUPPORTED', 'Модуль не объявил forecast=True')
        supplied = schedule.clone()
        supplied.status, supplied.checked_hash = 'DRAFT', None
        supplied.state_trace, supplied.diagnostics = [], {}
        identity = schedule_hash(supplied)
        result = self.module.run(supplied, self.context(supplied, 'forecast', seed=seed,
            **({'runtime_inputs':self.runtime_inputs} if self.module.runtime_inputs else {})))
        return checked_twin_result(result, supplied, expected_hash=identity)


class FunctionObserver(FunctionEngine):
    def exposure_actions(self, schedule):
        if not self.module.observation_kinds:
            raise PlannerError('EXPOSURE_CONTRACT_MISSING', 'Перечислите виды научных действий в observation_kinds')
        return [action.name for action in schedule.actions if action.kind in self.module.observation_kinds]

    @measured_engine_adapter('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        if self.module.instrument_selection:
            from planner.domain.simulation.science import checked_instrument_selection
            checked_instrument_selection(execution, engine_id=self.spec.plugin_id)
        return self.module.run(execution, self.context(execution, 'generate', seed=seed))


class FunctionScience(FunctionEngine):
    def infer(self, dataset):
        expected = dataset.provenance.get('measurement_hash')
        if expected is not None and expected != digest({'records': dataset.records, 'arrays': dataset.arrays}):
            raise PlannerError('SCIENCE_DATA_CHANGED', 'Измерения или их описание изменились')
        return self.module.run(dataset, self.context(dataset, 'infer'))

    def evaluation_status(self, scenario, result):
        missing = [item['metric'] for item in scenario.config.get('objectives', [])
                   if item['source'] == 'science' and result.metrics.get(item['metric']) is None]
        return {'feasibility_reason': '1155_SCIENCE_OBJECTIVE_UNAVAILABLE', 'unavailable_metrics': missing} if missing else {}


class FunctionOptimizer(FunctionEngine):
    def __init__(self, module, context=None):
        self.execution_context = context
        super().__init__(module)
        self.spec.capabilities['optimizer_modes'] = {mode: deepcopy(module.parameters) for mode in module.modes}

    def optimize(self, intent, variables, evaluator, directory, *, mode='pareto', control=None, progress=None, **parameters):
        bound = copy(self)
        bound.control = control
        context = bound.context(intent, 'optimize', parameters=parameters,
            variables=deepcopy(variables), evaluator=evaluator, directory=Path(directory), mode=mode, progress=progress)
        return self.module.run(intent, context)

    def sensitivity(self, intent, configurations, evaluator, directory, *, control=None, progress=None, **parameters):
        bound = copy(self)
        bound.control = control
        context = bound.context(intent, 'sensitivity', parameters=parameters,
            configurations=deepcopy(configurations), evaluator=evaluator, directory=Path(directory), progress=progress)
        return self.module.run(intent, context)


def plugin(*modules, name=None, factories=(), **options):
    """Готовый ApplicationPlugin для экспорта в entry point; функция-фабрика не нужна."""
    from planner.ports import ApplicationPlugin
    from planner.ports.execution.context import EngineFactory
    if any(not isinstance(module, Module) for module in modules):
        raise PlannerError('MODULE_INVALID', 'Нужны объявления Module')
    if any(not isinstance(factory, EngineFactory) and not callable(factory) for factory in factories) or 'register_engines' in options:
        raise PlannerError('MODULE_INVALID', 'Дополнительные движки задаются EngineFactory либо совместимой фабрикой без аргументов')
    def register(registry, **kwargs):
        for module in modules:
            registry.register_factory(EngineFactory(LEVELS[module.level][0], module.name,
                lambda context, module=module: module.engine(context=context)))
        for factory in factories:
            if isinstance(factory, EngineFactory):
                registry.register_factory(factory)
            else:
                instance = factory()
                registry.register_factory(EngineFactory(instance.spec.kind, instance.spec.plugin_id,
                    lambda context, factory=factory: factory()), _instance=instance)
    name = name or 'modules:' + ','.join(sorted(module.level + '/' + module.name for module in modules))
    return ApplicationPlugin(name=name, register_engines=register, **options)


def notebook_plugins(*modules, **options):
    """Добавить функции и описания входов ячейки к установленным расширениям."""
    from planner.runtime.extensions import installed_plugins
    return (*installed_plugins(), plugin(*modules, name=options.pop('name', 'notebook-computations'), **options))
