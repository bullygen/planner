"""Операции доменного workflow, исполняемые и журналируемые самим MSB."""

from msb_arch import Super

from planner.domain import (
    DynamicConstraintFeedback,
    EnsembleResult,
    OptimizationResult,
    PlanEvaluation,
)
from planner.domain.plans import edit_schedule, require_checked, schedule_hash
from planner.domain.mission.objectives import objective_units
from planner.errors import PlannerError
from planner.physics.units import convert_value, converted_values


class PlannerOperation(Super):
    """Общая композиция registry и сохраняемого объектного графа."""

    def __init__(self, planner):
        super().__init__(planner)
        self.planner = planner

    def keep(self, entity):
        """Идентичное содержимое имеет одинаковое имя; старые результаты не затираются."""
        from planner.runtime.runs.results import keep_result
        return keep_result(self.planner, entity, namespace=self.OPERATION)

    def engine(self, kind, scenario):
        """Выбрать установленный engine только из профиля текущего snapshot."""
        return self.planner.registry.resolve(kind, scenario)


class Prepare(PlannerOperation):
    """Подготовить программу наблюдений из мира и подключённых физических моделей."""

    OPERATION = "prepare"

    def _prepare_dataproduct(self, world, attributes):
        bound = self.planner.run_task(world, task="bind_experiment_system")
        return self.planner.run_task(bound, task="compile_experiment_system")


class Configure(PlannerOperation):
    """Создать из JSON именованную постановку, правило или процедуру."""
    OPERATION = "configure"

    def _configure_missionproject(self, obj, attributes):
        """JSON восстанавливает только перечисленные доменные типы, без загрузки кода."""
        if obj is not self.planner.project:
            raise PlannerError('PROJECT_CONTEXT_MISMATCH', 'Для другого проекта нужен его MissionPlanner')
        from planner.domain import PlanNode
        from planner.domain import configurable_types
        allowed = configurable_types()
        data = attributes["entity"]
        if not isinstance(data, dict) or not isinstance(data.get('provenance', {}), dict):
            raise PlannerError('CONFIG_TYPE_FORBIDDEN', 'Вход и его происхождение должны быть JSON-объектами')
        form = attributes.get('input_form', data.get('provenance', {}).get('input_form'))
        if form is not None:
            from planner.runtime.catalogue.input_forms import prepare_input
            data = prepare_input(self.planner.registry.application_plugins(), form, data, context=self.planner)
            data['provenance'] = {**data.get('provenance', {}), 'input_form': form}
        if data.get("type") not in allowed:
            raise PlannerError("CONFIG_TYPE_FORBIDDEN", "Этот тип создаётся только вычислительной операцией")
        if data["type"] == 'ScheduleCandidate':
            from planner.domain.jobs.run_outputs import configure_recorded_schedule
            entity = configure_recorded_schedule(self.planner, data)
        else:
            entity = allowed[data["type"]].from_dict(data)
        from planner.domain import ExperimentIntent
        if isinstance(entity, ExperimentIntent):
            from planner.domain.mission.program_origin import validate_program_origin
            validate_program_origin(entity)
        workflow_revision = attributes.get('workflow_revision', False)
        if not entity.name or (obj.get_item(entity.name) is not None and not workflow_revision):
            raise PlannerError("CONFIG_NAME_EXISTS", "Новая версия должна иметь новое непустое имя")
        # Произвольный JSON блока не удостоверяет его физическую проверку.
        if isinstance(entity, PlanNode):
            from planner.domain.hierarchy import validate_node
            def has_sealed(current):
                return current.mode in ("FROZEN", "REFERENCE") or any(has_sealed(child) for child in current.children)
            if has_sealed(entity) or entity.contract is not None:
                raise PlannerError("PLAN_RECHECK_REQUIRED", "Проверенные блоки и контракты создаются из проверенного расписания")
            validate_node(entity)
        from planner.runtime.runs.results import publish_named
        return publish_named(self.planner, entity, workflow_revision=workflow_revision)


class Freeze(PlannerOperation):
    """Зафиксировать выбранные действия после независимой проверки."""
    OPERATION = "freeze"

    def _freeze_schedulecandidate(self, obj, attributes):
        """Контракт сохраняет config hash; заявленные envelopes видны в инспекторе блока."""
        from planner.domain import BlockContract
        from planner.domain.plans import freeze_selection
        contract = BlockContract.from_dict(attributes["contract"])
        from planner.domain.hierarchy import configuration_hash
        if configuration_hash(obj.scenario) not in contract.validated_config_hashes:
            raise PlannerError("CONFIG_HASH_MISMATCH", "Контракт должен включать hash текущей конфигурации")
        return self.keep(freeze_selection(obj, attributes["action_ids"], name=attributes["name"], contract=contract))


class Schedule(PlannerOperation):
    """L2: построение расписания выбранным scheduler engine."""
    OPERATION = "schedule"

    def _schedule_experimentintent(self, obj, attributes):
        """Возвращать также неудачные попытки с причинами, а не фиктивный план."""
        from planner.domain.block_decisions import prepare_block_candidate
        obj, rejected = prepare_block_candidate(obj)
        if rejected is not None:
            return self.keep(rejected)
        from planner.runtime.engines.scheduling import planning_engine, run_scheduler
        engine = planning_engine(self.planner, obj.scenario, method=attributes.get('solver_method'))
        return self.keep(run_scheduler(engine, 'plan', obj))


class Check(PlannerOperation):
    """Проверить ограничения расписания после ручной правки или автоматического планирования."""
    OPERATION = "check"

    def _check_schedulecandidate(self, obj, attributes):
        """Полный пересчёт состояния по временной оси, включая downstream после правки."""
        obj = self.planner.materialize(obj)
        from planner.runtime.engines.scheduling import check_candidate
        from planner.runtime.runs.runtime_inputs import resolve_inputs, schedule_inputs
        inputs = resolve_inputs(self.planner, schedule_inputs(obj, attributes.get('inputs')))
        result = check_candidate(self.planner.registry, obj, inputs,
            revalidate_block_configuration=attributes.get("revalidate_block_configuration", False))
        if 'calendar_overlay' in obj.provenance:
            from copy import deepcopy
            result.provenance['calendar_overlay'] = deepcopy(obj.provenance['calendar_overlay'])
        return self.keep(result)


class Edit(PlannerOperation):
    """Ручная правка создаёт DRAFT с инвалидированной проверкой."""
    OPERATION = "edit"

    def _edit_schedulecandidate(self, obj, attributes):
        """Вход содержит список action_id/patch, как в Python tutorial и HTTP."""
        return self.keep(edit_schedule(obj, attributes["changes"], name=f"edit-{obj.name}"))


class Repair(PlannerOperation):
    """Независимый feedback L3 поступает в повторный поиск L2."""
    OPERATION = "repair"

    def _repair_schedulecandidate(self, obj, attributes):
        """При ручном repair исходные нарушения также передаются solver."""
        feedback = attributes.get("feedback")
        if feedback is None:
            saved = obj.diagnostics.get("dynamic_feedback")
            if saved is not None and obj.diagnostics.get("feedback_schedule_hash") == schedule_hash(obj):
                # MSB восстанавливает typed dict внутри diagnostics как Entity.
                feedback = saved.clone() if isinstance(saved, DynamicConstraintFeedback) else DynamicConstraintFeedback.from_dict(saved)
            else:
                feedback = DynamicConstraintFeedback(name="manual", violations=obj.violations)
        elif isinstance(feedback, dict):
            feedback = DynamicConstraintFeedback.from_dict(feedback)
        from planner.runtime.engines.scheduling import planning_engine, run_scheduler
        engine = planning_engine(self.planner, obj.scenario, method=attributes.get('solver_method'))
        options = {}
        if "window_s" in attributes:
            if not engine.spec.capabilities.get("local_window", False):
                raise PlannerError("ENGINE_CAPABILITY_MISSING", "Выбранный планировщик не поддерживает поиск в локальном окне")
            options = {"window_s": attributes["window_s"], "goal_ids": attributes.get("goal_ids")}
            if "quantum_s" in attributes:
                if not engine.spec.capabilities.get("local_quantum"):
                    raise PlannerError("ENGINE_CAPABILITY_MISSING", "Планировщик не поддерживает отдельный шаг окна")
                options["quantum_s"] = attributes["quantum_s"]
        elif "goal_ids" in attributes:
            raise PlannerError("PLANNING_WINDOW_INVALID", "Для выбора целей задайте window_s")
        result = run_scheduler(engine, 'repair', obj, feedback.clone(), **options)
        if 'external_model' in obj.provenance:
            from copy import deepcopy
            result.provenance['model_proposal_origin'] = {
                'plan':obj.name,'schedule_hash':schedule_hash(obj),'status':obj.status,
                'external_model':deepcopy(obj.provenance['external_model']),
                'decision':deepcopy(obj.provenance.get('decision_proposal',{}))}
        elif 'model_proposal_origin' in obj.provenance:
            from copy import deepcopy
            result.provenance['model_proposal_origin']=deepcopy(obj.provenance['model_proposal_origin'])
        if 'calendar_overlay' in obj.provenance:
            from copy import deepcopy
            result.provenance['calendar_overlay'] = deepcopy(obj.provenance['calendar_overlay'])
        return self.keep(result)


class Simulate(PlannerOperation):
    """Моделировать исполнение проверенного расписания. После правки расписания повторите проверку."""
    OPERATION = "simulate"

    def _simulate_schedulecandidate(self, obj, attributes):
        """Seed передаётся явно и остаётся в журнале MSB."""
        obj = self.planner.materialize(obj)
        from planner.domain.mission.program_origin import validate_program_origin
        validate_program_origin(obj)
        require_checked(obj)
        from planner.domain.simulation.dynamics import checked_twin_result
        supplied = obj.clone()
        identity = schedule_hash(supplied)
        from planner.runtime.runs.runtime_inputs import bind_inputs, check_inputs, input_provenance, resolve_inputs, schedule_inputs
        inputs=resolve_inputs(self.planner,schedule_inputs(obj,attributes.get('inputs')))
        engine,identities=bind_inputs(self.engine('twin',obj.scenario),inputs)
        evidence=input_provenance(inputs,identities)
        if obj.diagnostics.get('runtime_inputs') and obj.diagnostics['runtime_inputs']!=evidence:
            raise PlannerError('RUNTIME_INPUT_RECHECK_REQUIRED','Дополнительный вход изменился после проверки расписания')
        result = engine.simulate_nominal(supplied, attributes.get('seed', obj.scenario.seed))
        check_inputs(inputs,identities)
        result=checked_twin_result(result, supplied, expected_hash=identity)
        if inputs:
            result=type(result)(**(result.get() | {'provenance':{
                **result.provenance,'runtime_inputs':evidence}}))
        return self.keep(result)


class Synthesize(PlannerOperation):
    """L4 generator: передаются исполненные действия и их masks."""
    OPERATION = "synthesize"

    def _synthesize_twinrunresult(self, obj, attributes):
        """Частичный отказ L3 не запрещает анализ реально полученных измерений."""
        obj = self.planner.materialize(obj)
        from planner.runtime.engines.science import run_science
        return self.keep(run_science(self.engine('observation', obj.schedule.scenario), 'generate', obj,
                                    seed=attributes.get('seed', obj.schedule.scenario.seed)))


class Infer(PlannerOperation):
    """Оценка научных параметров и uncertainty отдельным engine."""
    OPERATION = "infer"

    def _infer_syntheticdataset(self, obj, attributes):
        """Нет скрытого quality score: результат engine содержит интерпретируемые метрики."""
        from planner.runtime.engines.science import run_science
        return self.keep(run_science(self.engine('science', obj.scenario), 'infer', self.planner.materialize(obj)))


def objective_values(schedule, science, twin, robustness=None, *, observation=None, plugins=None, source_kinds=None):
    """Выбрать метрики и перевести из объявленных L3/L4 единиц в единицы цели."""
    objective_units(schedule.scenario)
    values = {}
    planning = None
    for spec in schedule.scenario.config.get("objectives", []):
        source, key = spec["source"], spec["metric"]
        if source_kinds is not None and source not in source_kinds:
            continue
        if source == "science":
            if science is None:
                raise PlannerError('OBJECTIVE_UNAVAILABLE', 'Нет результата L4 для научной цели', metric=key)
            value = science.metrics.get(key)
            unit = science.metric_units.get(key)
        elif source == "planning":
            from planner.domain.preferences import soft_preferences, preference_report
            if key == "negative_log_suitability":
                preferences = soft_preferences(schedule.scenario, schedule.goals.get_items(), schedule.blocks)
                value = preference_report(preferences, schedule.actions)[key]
                unit = "1"
            else:
                if planning is None:
                    from planner.runtime.extensions import planning_metric_values
                    planning = planning_metric_values(schedule, plugins)
                value, unit = planning.get(key, (None, None))
        elif source == "execution":
            if key == "completed_exposure_s":
                from planner.plugins.twin.uncertainty import exposure_seconds
                value, unit = exposure_seconds(schedule, observation, twin.executed_actions), "s"
            elif key == "completed_actions":
                value, unit = len(twin.executed_actions), "1"
            else:
                value, unit = twin.metrics.get(key), twin.metric_units.get(key)
        elif source == "robustness":
            value = (robustness or {}).get(key)
            unit = (robustness or {}).get("metric_units", {}).get(key)
            if "bound" in spec and value is not None:
                if not isinstance(value, list) or len(value) != 2:
                    raise PlannerError("OBJECTIVE_INVALID", "bound требует двухэлементного интервала", metric=key)
                value = value[spec["bound"] == "upper"]
        elif source == "telemetry":
            # Проверять каждую выборку до min/max: NaN и bool нельзя скрыть свёрткой.
            samples = converted_values((row[key] for row in twin.telemetry if key in row),
                                       twin.telemetry_units.get(key), spec["unit"], field=key)
            unit = spec["unit"]
            if spec.get("reduction") == "min":
                value = min(samples, default=None)
            elif spec.get("reduction") == "max":
                value = max(samples, default=None)
            else:
                raise PlannerError("OBJECTIVE_INVALID", "Для telemetry нужны min/max и физическая единица")
        else:
            raise PlannerError("OBJECTIVE_INVALID", "Неизвестный источник objective", source=source)
        if value is None:
            raise PlannerError("OBJECTIVE_UNAVAILABLE", "Выбранный источник не выдал требуемую метрику", metric=key)
        values[spec["name"]] = convert_value(value, unit, spec["unit"], field=key)
    return values


def configured_science(registry, scenario):
    """Полная необязательная пара L4; отсутствие модели не создаёт пустую науку.

    Проверка общая для приборов и benchmark. Инженерные цели могут использовать
    только L2/L3; научная экспозиция требует явного контракта генератора наблюдений.
    """
    objective_units(scenario)
    return _science_engines(registry, scenario)


def _science_engines(registry, scenario):
    profile = scenario.profile
    if bool(profile.observation) != bool(profile.science):
        raise PlannerError('SCIENCE_PROFILE_INCOMPLETE', 'Для L4 нужны observation и science вместе')
    observation = registry.resolve('observation', scenario) if profile.observation else None
    science = registry.resolve('science', scenario) if profile.science else None
    for spec in scenario.config.get('objectives', []):
        if spec['source'] == 'science' and science is None:
            raise PlannerError('SCIENCE_REQUIRED', 'Научная цель требует выбранные движки L4', objective=spec['name'])
        if (spec['source'] == 'execution' and spec['metric'] == 'completed_exposure_s'
                and not callable(getattr(observation, 'exposure_actions', None))):
            raise PlannerError('EXPOSURE_CONTRACT_MISSING', 'Экспозиция требует явного выбора научных действий')
    return observation, science


def _score_execution(planner, scenario, plan, execution, science, engines, units):
    """Оценить исполненный план по целям опыта, включая доступность научной метрики."""
    observation_engine, science_engine = engines
    check = getattr(science_engine, 'evaluation_status', None)
    status = check(scenario, science) if check else {}
    if status.get('feasibility_reason'):
        return PlanEvaluation(name="science-objective-unavailable", schedule=plan, feasible=False,
            twin=execution, science=science, provenance=status)
    robustness = {}
    assessment = scenario.config.get("robustness")
    if assessment:
        robustness = planner.assess(plan, **assessment).summary
    objectives = objective_values(plan, science, planner.materialize(execution), robustness,
                                  observation=observation_engine, plugins=planner.registry.application_plugins())
    intervals = {}
    if robustness.get("success_interval"):
        for spec in plan.scenario.config.get("objectives", []):
            if spec["source"] == "robustness" and spec["metric"] == "success_probability":
                intervals[spec["name"]] = [convert_value(value, robustness["metric_units"]["success_interval"],
                    spec["unit"], field="success_interval") for value in robustness["success_interval"]]
    return PlanEvaluation(name="evaluation", schedule=plan, feasible=True, twin=execution,
                          science=science, robustness=robustness, objectives=objectives,
                          objective_units=units, objective_uncertainty=intervals)


class Evaluate(PlannerOperation):
    """Планирование, исполнение, ремонт и обработка через публичные операции MSB."""
    OPERATION = "evaluate"

    def _evaluate_experimentintent(self, obj, attributes):
        """Repair ограничен бюджетом; неудача не включается в feasible Pareto."""
        from planner.domain.mission.decision_changes import decision_changes
        result = self._evaluate(obj, obj.seed, attributes.get('repair_limit', 3), fixed=False)
        result.provenance['decision_changes'] = decision_changes(obj, result.schedule)
        return self.keep(result)

    def _evaluate_schedulecandidate(self, obj, attributes):
        """Проверить выбранные времена и заново выполнить L3 и доступный L4."""
        return self.keep(self._evaluate(obj, obj.scenario.seed, 0, fixed=True))

    def _evaluate(self, obj, seed, limit, *, fixed):
        units = objective_units(obj.scenario, script=False)
        engines = _science_engines(self.planner.registry, obj.scenario)
        _, science_engine = engines
        if type(limit) is not int or not 0 <= limit <= 100:
            raise PlannerError('REPAIR_LIMIT_INVALID', 'Бюджет repair должен быть целым в [0,100]')
        if obj.scenario.config.get("robustness"):
            from planner.runtime.fidelity import validate_assessment
            validate_assessment(obj.scenario, self.planner.registry, obj.scenario.config["robustness"])
        plan = self.planner.check(obj) if fixed else self.planner.schedule(obj)
        execution = None
        for iteration in range(limit + 1):
            if plan.status != "FEASIBLE":
                break
            execution = self.planner.simulate(plan, seed=seed)
            if execution.success or iteration == limit:
                break
            plan = self.planner.repair(plan, feedback=execution.feedback.to_dict())
        if plan.status != "FEASIBLE" or execution is None or not execution.success:
            return PlanEvaluation(name="infeasible", schedule=plan, feasible=False, twin=execution)
        science = None
        if science_engine is not None:
            # DAG и @references разрешает библиотека MSB; собственной реализации DAG нет.
            run = self.planner.pipeline({
                "data": {"operation": "synthesize", "obj": execution, "seed": seed},
                "science": {"operation": "infer", "obj": "@data"},
            })
            science = run.output
        return _score_execution(self.planner, obj.scenario, plan, execution, science, engines, units)


def optimize_repaired_plans(task, intent, options, repair, *, directory):
    """Проверить каждый вариант один раз без повторного планирования прошлого."""
    planner = task.planner
    engines = configured_science(planner.registry, intent.scenario)
    _, science_engine = engines

    def evaluate(candidate):
        plan = repair(candidate)
        execution = planner.simulate(plan, seed=candidate.seed) if plan.status == "FEASIBLE" else None
        if execution is None or not execution.success:
            return task.keep(PlanEvaluation(name="event-infeasible", schedule=plan, feasible=False, twin=execution))
        science = None
        if science_engine is not None:
            data = planner.synthesize(execution, seed=candidate.seed)
            science = planner.infer(data)
        units = objective_units(plan.scenario)
        return task.keep(_score_execution(planner, candidate.scenario, plan, execution, science, engines, units))

    result = task.engine("outer", intent.scenario).optimize(intent, options["variables"], evaluate,
        planner.run_directory / directory, mode="pareto",
        generations=options.get("generations", 10), population=options.get("population", 24),
        control=planner.control, progress=planner.progress)
    return task.keep(OptimizationResult(name="event-pareto", mode="pareto", results=result))


class Optimize(PlannerOperation):
    """L1 вызывается той же MSB поверхностью, что и ручная единичная оценка."""
    OPERATION = "optimize"

    def _optimize_experimentintent(self, obj, attributes):
        """Directory задаёт доверенный worker, а UI передаёт только budgets/variables."""
        if obj.scenario.config.get("robustness"):
            from planner.runtime.fidelity import validate_assessment
            validate_assessment(obj.scenario, self.planner.registry, obj.scenario.config["robustness"])
        if self.planner.run_directory is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Optimizer требует каталог durable run")
        engine = self.engine("outer", obj.scenario)
        mode = attributes.get("mode", "pareto")
        from planner.runtime.engines.optimization import run_optimizer
        result = run_optimizer(engine, obj, attributes, self.planner.evaluate,
                               self.planner.run_directory / 'outer',
                               control=self.planner.control, progress=self.planner.progress)
        return self.keep(OptimizationResult(name="outer", mode=mode, results=result))


class Assess(PlannerOperation):
    """Отдельная final/reliability оценка уже выбранного плана без нового L1 поиска."""
    OPERATION = "assess"

    def _assess_schedulecandidate(self, obj, attributes):
        """Размер ансамбля и rare strata сохраняются как часть версии результата."""
        from planner.runtime.fidelity import assess_configuration
        configuration = attributes["configuration"]
        assessment = {"configuration": configuration}
        if "fidelity_policy" in attributes:
            assessment["fidelity_policy"] = attributes["fidelity_policy"]
        result = assess_configuration(self.planner.materialize(obj), self.planner.registry, assessment,
                                      control=self.planner.control, progress=self.planner.progress)
        if "fidelity_policy" in attributes:
            configuration = configuration | {"fidelity_policy": attributes["fidelity_policy"]}
        samples = result.pop("samples")
        return self.keep(EnsembleResult(name="ensemble", schedule_hash=schedule_hash(obj), configuration=configuration,
                                       summary=result, samples=samples))


OPERATIONS = (Prepare, Configure, Freeze, Schedule, Check, Edit, Repair, Simulate, Synthesize, Infer, Evaluate, Optimize, Assess)
