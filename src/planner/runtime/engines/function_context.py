"""Общий контекст функций L1–L5 и проверка параметров вызова."""
import inspect
import json
from copy import deepcopy
from dataclasses import dataclass
from functools import wraps

from jsonschema import Draft202012Validator, ValidationError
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
from planner.domain.simulation.dynamics import checked_twin_result
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError
from planner.ports.runtime_budget import check_budget, consume_simulator_call
from planner.storage.local_project_store import digest

LEVELS = {'L1': ('outer', 'optimize'), 'L2': ('scheduler', 'schedule'),
          'L3': ('twin', 'simulate'), 'L4.generate': ('observation', 'synthesize'),
          'L4.infer': ('science', 'infer'), 'L5': ('training', 'train')}


class _CallbackFailure(Exception):
    def __init__(self, original):
        self.original, self.cause = original, original.__cause__
        super().__init__(str(original))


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
        self.parameters = _parameters(engine.module.parameters, {} if parameters is None else parameters)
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
        from planner.domain.simulation.routine_conditions import first_termination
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

    def evaluate(self, candidate, *, score=None):
        """Оценить вход L2–L4. Для критериев L1 с источником script вызовите с score.

        score получает копию успешной оценки с телеметрией и данными L4.
        Верните по имени критерия Quantity или пару (число, единица).
        None исключает точку из поиска. В кэше остаётся физическая оценка.
        """
        self.check()
        if 'evaluator' not in self.inputs:
            raise PlannerError('MODULE_EVALUATOR_UNAVAILABLE', 'Оценивание кандидатов доступно в контексте L1')
        from planner.domain.mission.objectives import objective_units, script_evaluation
        units = objective_units(self.scenario, script=score is not None)
        if score is not None and (not callable(score) or not units):
            raise PlannerError('OBJECTIVE_INVALID', 'Задайте функцию score и критерии с источником script')
        context = self.engine.execution_context
        if self._cache is None:
            from planner.runtime.runs.cache import EvaluationCache
            from planner.runtime.provenance import software_manifest
            if (score is not None and context and context.run_directory is not None
                    and self.inputs['directory'] == context.run_directory / 'outer'):
                self._cache = EvaluationCache.for_planner(context)
            else:
                self._cache = EvaluationCache(self.inputs['directory'] / 'evaluations', versions={
                    'software': context.software_manifest() if context else software_manifest(),
                    'module': self.engine.module.implementation()},
                    input_provider=context.evaluation_inputs if context else None)
        result, key = self._cache.evaluate(candidate, self.inputs['evaluator'])
        if score is not None and result.feasible:
            physical = context.materialize(result) if context else result
            scores = score(physical.clone() if physical is result else physical)
            self.check()
            result = script_evaluation(result, units, scores)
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
        from planner.domain.mission.objectives import objective_units
        fingerprints = {value['fingerprint']: key for key, value in self._evaluations.items()}
        rows = {}
        for evaluation in selected:
            key = fingerprints.get(evaluation.fingerprint())
            if key is None or not evaluation.feasible:
                raise PlannerError('OPTIMIZER_RESULT_INVALID', 'Фронт должен состоять из допустимых оценок этого вызова')
            context = self.engine.execution_context
            if context is not None and context.project is not None:
                # После возобновления в новом проекте в кэше есть оценка, а в проекте ещё нет её плана.
                from planner.domain.jobs.publications import record_publication
                plan = evaluation.schedule
                stored = context.project.get_all().get(plan.name)
                if stored is None:
                    require_checked(plan)
                    context.project.add_item(plan.clone())
                    record_publication(context.project, plan)
                elif stored.fingerprint() != plan.fingerprint():
                    raise PlannerError('RESULT_COLLISION', 'Сохранённое расписание отличается от выбранного')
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


def module_settings(scene, name, overrides):
    configured = scene.config.get('module_parameters', {})
    defaults = configured.get(name, {}) if isinstance(configured, dict) else None
    if not isinstance(defaults, dict) or not isinstance(overrides, dict):
        raise PlannerError('MODULE_PARAMETERS_INVALID', 'Параметры модуля должны быть объектом JSON')
    return {**defaults, **overrides}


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
        settings = module_settings(scene, self.module.name, kwargs.pop('parameters', {}))
        context = Context(self, source, operation, parameters=settings, **kwargs)
        context.check()
        return context
