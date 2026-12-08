"""Одинаковая функция (input, context) поверх стандартных операций MSB L1–L5.

Здесь только оформление вызовов. Физику, преобразование входов библиотеки
и смысл результата задаёт пользовательская функция.
"""
import inspect
import json
import marshal
from collections.abc import Callable
from copy import copy, deepcopy
from dataclasses import dataclass, field
from functools import wraps
from hashlib import sha256
from importlib import metadata
from pathlib import Path

from jsonschema import Draft202012Validator, SchemaError, ValidationError
from referencing import Registry

from planner.domain import (
    Action,
    DynamicConstraintFeedback,
    EngineSpec,
    ScheduleCandidate,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
)
from planner.domain.dynamics import checked_twin_result
from planner.domain.plans import intent_from_schedule, require_checked, schedule_hash
from planner.errors import PlannerError
from planner.ports.execution_measurements import measured_engine_adapter
from planner.ports.runtime_budget import check_budget, consume_simulator_call
from planner.storage.local_project_store import digest

LEVELS = {'L1': ('outer', 'optimize'), 'L2': ('scheduler', 'schedule'),
          'L3': ('twin', 'simulate'), 'L4.generate': ('observation', 'synthesize'),
          'L4.infer': ('science', 'infer'), 'L5': ('training', 'train')}
EMPTY_PARAMETERS = {'type': 'object', 'properties': {}, 'additionalProperties': False}


class _CallbackFailure(Exception):
    def __init__(self, original):
        self.original, self.cause = original, original.__cause__
        super().__init__(str(original))


def _function_identity(function):
    """Файл установленного модуля или код живой ячейки; JSON не загружает функции."""
    try:
        filename = Path(inspect.getfile(function))
    except (TypeError, OSError):
        filename = None
    if filename is not None and filename.is_file():
        return {'origin': 'file', 'module': function.__module__, 'function': function.__qualname__,
                'source': sha256(filename.read_bytes()).hexdigest()}
    code = getattr(function, '__code__', None)
    if code is None:
        raise PlannerError('MODULE_FUNCTION_INVALID', 'Нужна Python-функция с доступным файлом или кодом ячейки')
    return {'origin': 'notebook', 'function': function.__qualname__,
            'code': sha256(marshal.dumps(code)).hexdigest(), 'worker_installation_required': True}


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
        settings = scene.config.get('module_parameters', {}).get(self.name, {})
        settings = {**settings, **deepcopy(parameters)}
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

    def engine(self):
        """Создать обычный движок существующего реестра и операций MSB."""
        if self.level == 'L5':
            from planner.plugins.training.core.external import FunctionTrainer
            return FunctionTrainer(self)
        return {'L1': FunctionOptimizer, 'L2': FunctionScheduler, 'L3': FunctionTwin,
                'L4.generate': FunctionObserver, 'L4.infer': FunctionScience}[self.level](self)


@dataclass(frozen=True)
class OracleQuery:
    """Аргументы callback внешнего алгоритма без предположений о его типах данных."""
    args: tuple
    kwargs: dict


class Context:
    """Данные вызова, оформление результатов и явные физические пробы."""

    def __init__(self, engine, source, operation, *, seed=None, parameters=None, **inputs):
        self.engine, self.source, self.operation = engine, source, operation
        self.inputs = inputs
        self.parameters = _parameters(engine.module.parameters, parameters or {})
        self.seed = seed if seed is not None else getattr(source, 'seed', self.scenario.seed)
        self.oracle_calls = 0
        self.model_calls = 0
        self._evaluations = {}
        self._cache = None

    @property
    def scenario(self):
        return self.source.schedule.scenario if isinstance(self.source, TwinRunResult) else self.source.scenario

    def check(self):
        """Проверить остановку и общий бюджет; работает и в блокноте, и в worker."""
        self.engine.check_control()

    def call_simulator(self, function, *args, **kwargs):
        """Учесть один фактический вызов внешней модели непосредственно перед ним."""
        self.check()
        consume_simulator_call()
        self.model_calls += 1
        self.engine.native_runs += 1
        return function(*args, **kwargs)

    @property
    def fixed_actions(self):
        """Копии прошлого и закреплений для ограничений внешнего L2."""
        baseline = getattr(self.source, 'initial_schedule', None)
        if baseline is None:
            return []
        past = self.scenario.config.get('past_until_s', 0.)
        return [action.clone() for action in baseline.actions if action.locked or action.start_s < past]

    def schedule(self, actions, *, goals=None, horizon_s=None, include_fixed=True, **fields):
        """Оформить действия; физические параметры и исходная эпоха берутся из входа."""
        scene = self.scenario.clone()
        if horizon_s is not None:
            if not 0 < horizon_s <= scene.horizon_s:
                raise PlannerError('ORACLE_HORIZON_INVALID', 'Проба должна лежать внутри горизонта исходной задачи')
            scene.horizon_s = horizon_s
        actions = [action.clone() if isinstance(action, Action) else Action.from_dict(action) for action in actions]
        if include_fixed:
            names = {action.name for action in actions}
            actions += [action for action in self.fixed_actions if action.name not in names]
        selected = goals if goals is not None else self.source.goals
        return ScheduleCandidate(name='module-' + self.engine.spec.plugin_id,
            scenario=scene, goals=selected.clone(), actions=actions,
            blocks=[block.clone() for block in getattr(self.source, 'blocks', [])], **fields)

    def execution(self, *, success, executed_actions, telemetry=(), telemetry_units=None,
                  final_state=None, feedback=None, fidelity='model', **fields):
        """Оформить ответ модели без ручного копирования snapshot и расчёта его идентичности."""
        fields = self._output_fields(fields)
        return TwinRunResult(name='module-' + self.engine.spec.plugin_id, schedule=self.source.clone(),
            success=success, executed_actions=list(executed_actions), telemetry=list(telemetry),
            telemetry_units=telemetry_units or {}, final_state=final_state or {},
            feedback=feedback or DynamicConstraintFeedback(name='feedback'), fidelity=fidelity, **fields)

    def condition_event(self, execution, samples):
        """Проверить фактические отсчёты, записать подтверждение и вернуть первую отсечку.

        samples(action, rule, entry_only) читает выходы внешней библиотеки.
        При событии функция run должна оформить неуспех, маску завершённых
        действий и состояние на отсечке по API своей модели. Состояние и
        остановка аппаратуры этим помощником не выдумываются.
        """
        self.check()
        if self.engine.module.level != 'L3' or not self.engine.module.condition_sources:
            raise PlannerError('MODULE_CONDITIONS_UNAVAILABLE', 'Объявите condition_sources у L3')
        if not isinstance(execution, TwinRunResult) or not callable(samples):
            raise PlannerError('MODULE_CONDITIONS_INVALID', 'Нужны ответ L3 и функция чтения отсчётов')
        if schedule_hash(execution.schedule) != schedule_hash(self.source):
            raise PlannerError('TWIN_RESULT_MISMATCH', 'Отсчёты относятся к другому расписанию')
        from planner.domain.routine_conditions import first_termination
        assessment = {}
        event = first_termination(self.source, samples, assessment=assessment)
        execution.provenance['condition_assessment'] = assessment
        return event

    def dataset(self, *, records=(), arrays=None, fidelity='synthetic', **fields):
        """Оформить измерения для исходного исполнения; пригодность определяет генератор."""
        records, arrays = list(records), arrays or {}
        fields = self._output_fields(fields)
        fields['provenance']['measurement_hash'] = digest({'records': records, 'arrays': arrays})
        fields['provenance']['seed'] = self.seed
        return SyntheticDataset(name='module-' + self.engine.spec.plugin_id,
            scenario=self.scenario.clone(), schedule_hash=schedule_hash(self.source.schedule),
            records=records, arrays=arrays, fidelity=fidelity, **fields)

    def science(self, *, metrics, units, inference=None, fidelity='model', **fields):
        """Оформить метрики с явными единицами и связью с исходными данными."""
        fields = self._output_fields(fields)
        fields['provenance']['schedule_hash'] = self.source.schedule_hash
        if 'measurement_hash' in self.source.provenance:
            fields['provenance']['measurement_hash'] = self.source.provenance['measurement_hash']
        return ScienceEvaluation(name='module-' + self.engine.spec.plugin_id, metrics=metrics,
            metric_units=units, inference=inference or {}, fidelity=fidelity, **fields)

    def _output_fields(self, fields):
        fields = dict(fields)
        fields['provenance'] = {**fields.get('provenance', {}), 'engine': self.engine.spec.to_dict()}
        return fields

    def exposure_actions(self):
        """Научные действия, объявленные один раз в observation_kinds модуля."""
        return self.engine.exposure_actions(self.source.schedule)

    def evaluate(self, candidate):
        """Настоящий L2–L4 evaluator с общим дисковым кэшем и проверкой остановки."""
        self.check()
        if 'evaluator' not in self.inputs:
            raise PlannerError('MODULE_EVALUATOR_UNAVAILABLE', 'Оценивание кандидатов доступно в контексте L1')
        if self._cache is None:
            from planner.plugins.outer.optimization.nsga import EvaluationCache
            from planner.runtime.provenance import software_manifest
            self._cache = EvaluationCache(self.inputs['directory'] / 'evaluations', versions={
                'software': software_manifest(), 'module': self.engine.module.implementation()})
        result, key = self._cache.evaluate(candidate, self.inputs['evaluator'])
        self._evaluations[key] = {'fingerprint': result.fingerprint(), 'feasible': result.feasible,
            'schedule': result.schedule.name, 'objectives': deepcopy(result.objectives),
            'objective_units': deepcopy(result.objective_units)}
        progress = self.inputs.get('progress')
        if progress is not None:
            progress({'stage': 'external_l1', 'evaluation_count': len(self._evaluations)})
        return result

    def call_algorithm(self, function, *args, **kwargs):
        """Передать callbacks библиотеке, сохранив исходную PlannerError при её оборачивании."""
        self.check()
        failures = []
        def protect(value):
            if not callable(value) or isinstance(value, type):
                return value
            @wraps(value)
            def callback(*arguments, **options):
                if failures:
                    raise failures[0]
                try:
                    return value(*arguments, **options)
                except PlannerError as error:
                    wrapped = _CallbackFailure(error)
                    failures.append(wrapped)
                    raise wrapped from error
            return callback
        try:
            result = function(*(protect(value) for value in args), **{key: protect(value) for key, value in kwargs.items()})
        except _CallbackFailure as error:
            raise error.original from error.cause
        if failures:
            raise failures[0].original from failures[0].cause
        return result

    def front(self, selected, **diagnostics):
        """Оформить выбранные алгоритмом реальные оценки без ручных счётчиков/единиц."""
        from planner.domain.objectives import objective_units
        fingerprints = {value['fingerprint']: key for key, value in self._evaluations.items()}
        rows = {}
        for evaluation in selected:
            key = fingerprints.get(evaluation.fingerprint())
            if key is None or not evaluation.feasible:
                raise PlannerError('OPTIMIZER_RESULT_INVALID', 'Фронт должен состоять из допустимых оценок этого вызова')
            saved = self._evaluations[key]
            rows[key] = {'cache_key': key, **{name: deepcopy(saved[name])
                         for name in ('schedule', 'objectives', 'objective_units')}}
        return {**diagnostics, 'front': list(rows.values()), 'evaluation_count': len(self._evaluations),
                'feasible_count': sum(value['feasible'] for value in self._evaluations.values()),
                'objective_units': objective_units(self.scenario)}

    def oracle(self, *args, **kwargs):
        """Callback для любого внешнего L2; перевод задаётся ровно одной функцией oracle."""
        if self.engine.module.oracle is None:
            raise PlannerError('ORACLE_NOT_CONFIGURED', 'Модуль не объявил функцию связи с L3')
        self.check()
        self.oracle_calls += 1
        return self.engine.module.oracle(OracleQuery(args=args, kwargs=kwargs), self)

    def simulate(self, trial, *, forecast=False):
        """Проверить типовую программу выбранным L3; это проба поиска, не сохранённое исполнение.

        forecast=True требует настоящего forecast_prefix. Для полной типовой
        программы выполняется структурная проверка и simulate_nominal.
        """
        twin = getattr(self.engine, 'twin', None)
        if twin is None:
            raise PlannerError('TWIN_REQUIRED', 'L2 должен получить выбранный цифровой двойник')
        if not isinstance(trial, ScheduleCandidate):
            raise PlannerError('ORACLE_INPUT_INVALID', 'Типовая программа должна быть ScheduleCandidate')
        if trial.scenario.scenario not in twin.spec.scenarios:
            raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Типовая программа не поддерживается выбранным L3')
        self.check()
        trial = trial.clone()
        if forecast:
            method = getattr(twin, 'forecast_prefix', None)
            if not callable(method) or twin.spec.capabilities.get('planning_prefix') is False:
                raise PlannerError('TWIN_FORECAST_UNSUPPORTED', 'Выбранный L3 не объявил прогноз неполной программы')
        else:
            from planner.plugins.scheduler.checker import check_schedule
            trial = check_schedule(trial, dynamics=False)
            require_checked(trial)
            method = twin.simulate_nominal
        identity = schedule_hash(trial)
        result = method(trial, seed=self.seed)
        self.model_calls += 1
        return checked_twin_result(result, trial, expected_hash=identity)


def _parameters(schema, supplied):
    if not isinstance(supplied, dict):
        raise PlannerError('MODULE_PARAMETERS_INVALID', 'Параметры должны быть JSON объектом')
    values = {name: deepcopy(field['default']) for name, field in schema.get('properties', {}).items() if 'default' in field}
    values.update(deepcopy(supplied))
    try:
        json.dumps(values, allow_nan=False)
        Draft202012Validator(schema, registry=Registry()).validate(values)
    except (TypeError, ValueError, ValidationError) as error:
        raise PlannerError('MODULE_PARAMETERS_INVALID', 'Параметры не соответствуют схеме модуля') from error
    return values


class FunctionEngine:
    def __init__(self, module):
        self.module, self.control = module, None
        self.native_runs = 0
        kind, operation = LEVELS[module.level]
        capabilities = {'module_api': 'function-context-1.0', 'level': module.level,
            'operation': operation, 'parameters_schema': deepcopy(module.parameters),
            'description': inspect.getdoc(module.run) or ''}
        if module.data_schema is not None:
            capabilities['data_schema'] = deepcopy(module.data_schema)
        if module.instrument_selection:
            capabilities['instrument_selection'] = True
        self.spec = EngineSpec(name=module.name, plugin_id=module.name, kind=kind, plugin_version=module.version,
            scenarios=list(module.scenarios), implementation_digest=digest(module.implementation()), capabilities=capabilities)

    def bind_run_control(self, control):
        self.control = control

    def check_control(self):
        if self.control is not None:
            self.control.check() if hasattr(self.control, 'check') else self.control()
        check_budget()

    def provenance_inputs(self):
        return self.module.implementation()

    def context(self, source, operation, **kwargs):
        self.check_control()
        scene = source.schedule.scenario if isinstance(source, TwinRunResult) else source.scenario
        defaults = scene.config.get('module_parameters', {}).get(self.module.name, {})
        overrides = kwargs.pop('parameters', {})
        if not isinstance(defaults, dict) or not isinstance(overrides, dict):
            raise PlannerError('MODULE_PARAMETERS_INVALID', 'Параметры модуля должны быть JSON объектом')
        kwargs['parameters'] = {**defaults, **overrides}
        context = Context(self, source, operation, **kwargs)
        context.check()
        return context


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
            from planner.domain.science import checked_instrument_selection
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
    def __init__(self, module):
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
    from planner.ports.execution_context import EngineFactory
    from planner.runtime.extensions import ApplicationPlugin
    if any(not isinstance(module, Module) for module in modules):
        raise PlannerError('MODULE_INVALID', 'Нужны объявления Module')
    if any(not isinstance(factory, EngineFactory) and not callable(factory) for factory in factories) or 'register_engines' in options:
        raise PlannerError('MODULE_INVALID', 'Дополнительные движки задаются EngineFactory либо совместимой фабрикой без аргументов')
    def register(registry, **kwargs):
        for module in modules:
            registry.register_factory(EngineFactory(LEVELS[module.level][0], module.name,
                lambda context, module=module: module.engine()))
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
