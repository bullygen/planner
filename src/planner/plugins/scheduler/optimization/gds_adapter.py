"""L2, общий adapter antennaarray/spacecraft/svlbi к public asc-gds API.

Компиляция окон/ресурсов и вызов solver общие. Физические callbacks разделены
по сценариям: antenna_callbacks.py отвечает только за наземные приводы.
Наличие структурного GDS расписания само по себе не подтверждает динамику КА.
"""

import math
from copy import deepcopy
from typing import ClassVar

import gds

from planner.domain import Action, ExperimentIntent, ScheduleCandidate
from planner.domain.hierarchy import flatten_node
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import source_coordinates, unit_direction
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.statistics import ProblemAudit, measured_search
from planner.runtime.registry import engine_spec


class GdsScheduler:
    """Поиск GDS и независимое подтверждение результата после декодирования."""

    SCENARIOS = ('antennaarray', 'spacecraft', 'svlbi')
    IMPLEMENTATION_FILES: ClassVar = {"initial_assignment": "initial_assignment.py",
                            "dynamics_contract": '../../../ports/dynamics.py',
                            'antenna_instruments': '../../experiment/antenna/instruments.py',
                            'instrument_measurement_contract': '../../science/instruments.py',
                            "dynamic_result_contract": '../../../domain/dynamics.py',
                            "routine_guard": '../routine_callbacks.py', "routine_contract": '../../../domain/routines.py',
                            "receiver_bands": '../../../physics/instrumentation/instrument_bands.py',
                            "calibration_frequencies": '../../science/astrometry/calibration_updates.py',
                            "ground_array": '../../science/astrometry/ground_array.py',
                            "recovery_data": '../../twin/spacecraft/spacecraft_recovery.py',
                            "dump_requirements": '../../twin/spacecraft/spacecraft_dump_failures.py',
                            "soft_preferences": '../preferences.py', "preference_contract": '../../../domain/preferences.py',
                            "network_preferences": 'network_preferences.py',
                            "search_evidence": 'search_view.py',
                            "spacecraft_preferences": '../spacecraft/spacecraft_preferences.py',
                            "spacecraft_preference_metrics": '../spacecraft/spacecraft_preference_metrics.py',
                            "spacecraft_preference_policy": '../spacecraft/preference_contract.py',
                            'program_labels': '../spacecraft/spacecraft_programs.py',
                            "formula_language": '../../../domain/expressions.py',
                            "planning_window": '../window.py', "checker": '../checker.py', "plan_validation": '../../../domain/plans.py',
                            "hard_formulas": '../formulas.py', "formula_contract": '../../../domain/formula_constraints.py',
                            "precedence_contract": '../../../domain/precedence.py',
                            "block_decisions": '../../../domain/block_decisions.py', "hierarchy": '../../../domain/hierarchy.py',
                            "block_model": '../../../domain/models.py',
                            "conditions": '../../../domain/routine_conditions.py', "antenna_callbacks": '../antenna/antenna_callbacks.py',
                            "observation_predicates": '../spacecraft/spacecraft_predicates.py',
                            "observation_condition_groups": '../../../domain/observation_conditions.py',
                            "spacecraft_callbacks": '../spacecraft/spacecraft_callbacks.py', "antenna_conditions": '../../twin/antenna/antenna_routines.py',
                            "transition_evidence": '../../twin/spacecraft/spacecraft_transition.py',
                            "spacecraft_controls": '../spacecraft/spacecraft_controls.py',
                            "concurrent_resources": '../concurrent_resources.py',
                            "resource_contract": '../../../domain/concurrent_resources.py',
                            "spacecraft_parallel": '../spacecraft/spacecraft_parallel.py',
                            "downlink_streams": '../../twin/spacecraft/spacecraft_downlink.py',
                            "downlink_goals": '../spacecraft/spacecraft_downlink.py',
                            "spacecraft_calibration": '../spacecraft/spacecraft_calibration.py',
                            "svlbi_calibration": '../spacecraft/interferometry_calibration.py',
                            "svlbi_sequence": '../spacecraft/observation_sequence.py',
                            "svlbi_receivers": '../../twin/spacecraft/receiver_modes.py',
                            "roll_contract": '../spacecraft/spacecraft_roll.py',
                            "antenna_counters": '../../../physics/antenna/antenna_counters.py',
                            "antenna_geometry": '../../../physics/antenna/antenna.py', "horizon_mask": '../../../physics/antenna/antenna_horizon.py',
                            "antenna_visits": '../antenna/antenna_visits.py', "visit_rules": '../antenna/antenna_visit_rules.py'}

    def __init__(self, spacecraft_twin=None, *, physical_checks=True, twin=None,
                 dynamics_adapter=None, scenarios=None, plugin_id=None):
        required = {"search_statistics": 1, "schedule_validator": 1, "placement_suitability": 1,
                    "duration_context": 1, "network_weights": 2, "initial_assignment": 1,
                    "empty_domain_error": 1, "run_diagnostics": 1, "comparison_policy": 1}
        capabilities = gds.capabilities()
        compact_api = all(callable(getattr(gds.CompiledProblem, name, None))
                          for name in ('evaluate_summary', 'domain_columns', 'placement'))
        if gds.API_VERSION != 2 or not compact_api or any(capabilities.get(key, 0) < value for key, value in required.items()):
            raise PlannerError("ENGINE_CAPABILITY_REQUIRED", "Нужен GDS 0.3.0 с API 2 и компактной оценкой",
                               required=required, available=capabilities)
        if spacecraft_twin is not None and twin is not None and spacecraft_twin is not twin:
            raise PlannerError('TWIN_BINDING_CONFLICT', 'Переданы разные исполнители динамики')
        if dynamics_adapter is not None and not callable(getattr(dynamics_adapter, 'prepare', None)):
            raise PlannerError('DYNAMICS_ADAPTER_INVALID', 'Нужен адаптер с методом prepare')
        self.spacecraft_twin = twin if twin is not None else spacecraft_twin
        self._selected_twin = twin
        self.dynamics_adapter = dynamics_adapter
        self.physical_checks = physical_checks
        supported = tuple(scenarios) if scenarios is not None else self.SCENARIOS
        self.spec = engine_spec(type(self), "scheduler", plugin_id or ("gds" if physical_checks else "gds_structure_teacher"),
                                scenarios=supported, repair=True, selected_twin=True, solver_methods=['solve_gds', 'greedy', 'min_conflicts'],
                                external_dynamics_adapter=dynamics_adapter is not None,
                                soft_constraints=["formula", "suitability", "precedence"], soft_scopes=["scenario", "plan_node"],
                                hard_formula_constraints=True, formula_scopes=["scenario", "plan_node"],
                                block_start_decisions=True,
                                dynamic_network_weights=dynamics_adapter is None or
                                    callable(getattr(dynamics_adapter, 'network_weight_provider', None)),
                                local_window=True, local_quantum=True,
                                block_configuration_revalidation=physical_checks and (dynamics_adapter is None or
                                    getattr(dynamics_adapter, 'block_configuration_revalidation', False)),
                                external_durations=physical_checks, physical_checks=physical_checks,
                                automatic_momentum_scenarios=[name for name in ('spacecraft', 'svlbi') if name in supported]
                                    if physical_checks else [],
                                gds_version=gds.__version__, gds_api_version=gds.API_VERSION)

    def with_solver_method(self, method):
        from copy import copy
        if method not in self.spec.capabilities['solver_methods']:
            raise PlannerError('GDS_METHOD_UNAVAILABLE', 'Метод не поддерживает выдачу одного расписания', method=method)
        bound = copy(self)
        bound.solver_method = method
        return bound

    def with_twin(self, twin):
        """Привязать модель только к этому запросу; реестр и другие проекты сохраняются."""
        from copy import copy
        bound = copy(self)
        bound.spacecraft_twin = bound._selected_twin = twin
        return bound

    def provenance_inputs(self):
        """Код внешнего связующего модуля участвует в происхождении оценок."""
        if self.dynamics_adapter is None:
            return {'dynamics_adapter': None}
        from planner.runtime.registry import implementation_manifest
        result = {'implementation': implementation_manifest(type(self.dynamics_adapter))}
        provider = getattr(self.dynamics_adapter, 'provenance_inputs', None)
        if callable(provider):
            result['inputs'] = provider()
        return {'dynamics_adapter': result}

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Проверка включает физику; F0 явно запрашивает только структуру."""
        return check_schedule(schedule, dynamics=dynamics, twin=twin,
                              revalidate_block_configuration=revalidate_block_configuration)

    def network_weight_provider(self, *, intent, goals, window, origin_s, quantum_s, physical_callbacks):
        """Подключить к L2 функцию, которая принимает compiled и state и возвращает gds.NetworkWeights.

        Плагин прибора переопределяет метод в plugins/scheduler. Здесь нет
        предпочтений по умолчанию: единицы, нормировки и физический replay
        задаются моделью. physical_callbacks позволяет повторно использовать
        тот же L3 контекст, который рассчитывает длительности и переходы.
        """
        if intent.scenario.config.get('scheduling_preferences') is None or not self.physical_checks:
            return None
        if self.dynamics_adapter is not None:
            factory = getattr(self.dynamics_adapter, 'network_weight_provider', None)
            if not callable(factory):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Внешний адаптер не объявил динамические предпочтения')
            return factory(intent=intent, goals=goals, window=window, origin_s=origin_s,
                           quantum_s=quantum_s, physical_callbacks=physical_callbacks)
        from planner.plugins.scheduler.spacecraft.spacecraft_preferences import SpacecraftPreferenceProvider
        if physical_callbacks is None:
            raise PlannerError('PHYSICAL_MODEL_REQUIRED', 'Ресурсные предпочтения требуют подключённой модели КА')
        return SpacecraftPreferenceProvider(physical_callbacks, quantum_s=quantum_s, window=window)

    def compile(self, intent, *, window=None, revalidate_block_configuration=False, _callback_report=None):
        """Компилировать кандидатов в сетку GDS; domain physics остаётся за callback."""
        from planner.domain.block_decisions import prepare_block_starts
        original = intent
        intent = prepare_block_starts(intent)
        if window is not None and intent is not original:
            raise PlannerError('BLOCK_MOVE_WINDOW_INVALID', 'Перенос блока выполняйте отдельным L1 поиском; локальный repair сохраняет protected действия')
        from planner.plugins.scheduler.spacecraft.spacecraft_controls import prepare_controls
        intent = prepare_controls(intent, window)
        scenario, config = intent.scenario, intent.scenario.config
        if self.physical_checks and self.dynamics_adapter is None and scenario.scenario == 'antennaarray':
            from inspect import unwrap

            from planner.plugins.twin.antenna.antennaarray import AntennaTwin
            try:
                model = unwrap(self._selected_twin)
            except ValueError as error:
                raise PlannerError('SCHEDULER_TWIN_INCOMPATIBLE', 'Циклическая обёртка цифрового двойника') from error
            if self._selected_twin is not None and type(model) is not AntennaTwin:
                raise PlannerError('SCHEDULER_TWIN_INCOMPATIBLE',
                                   'Встроенные антенные callbacks требуют своей физики; выберите совместимый L2 для нового двойника')
            antenna_twin = self._selected_twin if self._selected_twin is not None else AntennaTwin()
            if self._selected_twin is None and scenario.profile.twin not in ('', 'antenna'):
                raise PlannerError('SCHEDULER_BINDING_REQUIRED', 'Сначала свяжите L2 с выбранным цифровым двойником')
        from planner.plugins.scheduler.spacecraft.preference_contract import validate as validate_preferences
        validate_preferences(scenario, intent.goals.get_items())
        from planner.plugins.scheduler.spacecraft.spacecraft_programs import validate as validate_programs
        validate_programs(scenario, intent.goals.get_items())
        from planner.domain.routines import validate_routine_bindings
        validate_routine_bindings(intent)
        if scenario.scenario == 'spacecraft':
            from planner.plugins.scheduler.spacecraft.spacecraft_predicates import validate_predicate_bindings
            validate_predicate_bindings(scenario, intent.goals.get_items(), intent.blocks)
        from planner.domain.preferences import soft_preferences
        preferences = soft_preferences(scenario, intent.goals.get_items(), intent.blocks)
        from planner.domain.formula_constraints import block_formulas, snapshot_formulas
        formulas = snapshot_formulas(scenario, intent.goals.get_items()) + block_formulas(scenario, intent.blocks)
        from planner.domain.precedence import block_precedences, snapshot_precedences, validate_precedence
        snapshot_precedences(scenario, intent.goals.get_items())
        nested_precedences = block_precedences(scenario, intent.blocks)
        # Проверить физический каталог до создания native сетки/состояния GDS.
        astronomical = scenario.scenario in {'antennaarray', 'spacecraft', 'svlbi'}
        source_rows = config['sources'] if astronomical else []
        for source in source_rows:
            source_coordinates(source)
        if scenario.scenario == "antennaarray":
            from planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
            checkpoint = execution_checkpoint(scenario)
            if checkpoint and (window is None or window.start_s < checkpoint["resume_s"]):
                raise PlannerError("ANTENNA_EVENT_WINDOW_INVALID", "Для событийного продолжения нужно окно после окончания торможения", resume_s=checkpoint["resume_s"])
        quantum = window.quantum_s if window else scenario.time_quantum_s
        origin = window.start_s if window else 0.
        end = window.end_s if window else scenario.horizon_s
        selected_goals = window.local_goals() if window else None
        horizon = math.floor((end - origin) / quantum)
        from planner.plugins.scheduler.preferences import SuitabilityTrace
        trace = SuitabilityTrace(horizon, origin, quantum) if _callback_report is not None else None
        if trace is not None:
            _callback_report['suitability_trace'] = trace
        goals = [goal.clone() for goal in intent.goals.get_items() if selected_goals is None or goal.name in selected_goals]
        cells = horizon * len(goals)
        if cells > config.get("max_gds_grid_cells", 2_000_000):
            raise PlannerError("COMPUTE_BUDGET", "Сетка GDS превышает бюджет; уменьшите горизонт или планируйте отдельные блоки", cells=cells)
        problem = gds.Problem(horizon, quantum)
        resource = gds.Resource()
        resource.name = ("Сеть антенн" if scenario.scenario == "antennaarray" else
                         "Космический аппарат" if astronomical else "Последовательные действия")
        resource.sequence = True
        fixed = {item["goal_id"]: item for item in config.get("locked_actions", [])}
        forced_omit = set(intent.decisions.get("omit_goal_ids", []))
        if forced_omit - {g.name for g in intent.goals.get_items()}:
            raise PlannerError("GOAL_UNKNOWN", "omit_goal_ids содержит неизвестную цель")
        if window:
            fixed.update({a.goal_id: a.to_dict() for a in window.preserved if a.goal_id in selected_goals})
        for goal in goals:
            if goal.name in fixed:
                saved = fixed[goal.name]
                goal.duration_s = saved["duration_s"]
                # Callback и final decode должны исполнять один и тот же frozen
                # payload, даже когда требуемая экспозиция исходной цели короче.
                goal.parameters = deepcopy(saved["parameters"])
        sources = {s["source_id"]: s for s in source_rows}
        if scenario.scenario == "svlbi":
            from planner.plugins.scheduler.spacecraft.interferometry_calibration import resolved_sources
            sources = resolved_sources(scenario)
        constraints = list(config.get("constraints", [])) + nested_precedences
        block_members = {key for block in intent.blocks for key in block.goal_map.values()}
        if scenario.scenario == "spacecraft":
            from planner.plugins.scheduler.spacecraft.spacecraft_calibration import (
                calibration_constraints,
                calibration_sources,
            )
            constraints.extend(calibration_constraints(intent.goals))
            for source in calibration_sources(scenario):
                previous = sources.get(source["source_id"])
                if previous is not None and any(previous.get(k) != source[k] for k in ("frame", "ra_rad", "dec_rad")):
                    raise PlannerError("CALIBRATION_SOURCE_CONFLICT", "Координаты калибратора расходятся с каталогом сценария")
                sources.setdefault(source["source_id"], source)
        stations = config.get("stations", [])
        preserved_ids = {action.goal_id for action in window.preserved} if window else set()
        required_before = {rule['expression']['before'] for rule in constraints
                           if rule.get('kind') != 'soft' and rule.get('expression', {}).get('kind') == 'precedence'
                           and rule['expression']['after'] in preserved_ids}
        prefix = window.prefix() if window else None
        dynamics_context = None
        if self.physical_checks and self.dynamics_adapter is not None:
            if self.spacecraft_twin is None:
                raise PlannerError('TWIN_REQUIRED', 'Внешний динамический адаптер требует выбранный L3')
            dynamics_context = self.dynamics_adapter.prepare(scenario, goals, twin=self.spacecraft_twin,
                origin_s=origin, planning_quantum_s=quantum, prefix=prefix,
                forecast_end_s=end, constraint_goals=intent.goals.get_items())
            state = getattr(dynamics_context, 'initial_state', None)
            name = getattr(dynamics_context, 'resource_name', None)
            if (not callable(getattr(dynamics_context, 'install', None)) or
                    not isinstance(state, (list, tuple)) or not state or
                    any(type(value) not in (int, float) or not math.isfinite(value) for value in state) or
                    not isinstance(name, str) or not name.strip()):
                raise PlannerError('DYNAMICS_ADAPTER_INVALID', 'Контексту нужны install, имя ресурса и конечное initial_state')
            resource.initial_state, resource.name = list(state), name
        elif scenario.scenario == "antennaarray":
            from planner.plugins.scheduler.antenna.antenna_callbacks import scheduler_state_vector
            resource.initial_state = scheduler_state_vector(stations, sources)
            if prefix is not None and self.physical_checks:
                structural = check_schedule(prefix)
                if structural.status != "FEASIBLE":
                    raise PlannerError("WINDOW_PREFIX_INVALID", "Предшествующие действия нарушают ограничения", violations=[v.to_dict() for v in structural.violations])
                errors, _, states, _ = antenna_twin.drive_trace(structural)
                if errors:
                    raise PlannerError("WINDOW_PREFIX_INVALID", "Предшествующие действия не исполнены", violations=[v.to_dict() for v in errors])
                resource.initial_state = scheduler_state_vector(stations, sources, states)
        else:
            resource.initial_state = [0.]
        problem.add_resource(resource)
        from planner.plugins.scheduler.concurrent_resources import GdsConcurrentResources
        auxiliaries, auxiliary_resource = set(), None
        primary_names = {}
        if scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary, validate_auxiliary
            if 'concurrent_actions' in config:
                from planner.plugins.scheduler.spacecraft.spacecraft_parallel import validate_lanes
                validate_lanes(goals)
            auxiliaries = {i for i, goal in enumerate(goals) if auxiliary(goal)}
            if auxiliaries:
                if 'concurrent_actions' not in config:
                    raise PlannerError('COMPATIBILITY_MATRIX_REQUIRED', 'Параллельные действия требуют concurrent_actions')
                for i in auxiliaries:
                    validate_auxiliary(goals[i])
                extra = gds.Resource()
                extra.name, extra.sequence, extra.capacity, extra.initial_state = 'Бортовые действия', False, float(len(auxiliaries)), [0.]
                auxiliary_resource = problem.add_resource(extra)
            primary_names = {'spacecraft': 0}
        concurrency = GdsConcurrentResources(problem, config, goals, primary_names)
        for goal_index, goal in enumerate(goals):
            action = gds.Action()
            action.name, action.priority = goal.name, goal.priority
            # Вставленный блок сохраняет состав даже при optional исходной цели.
            action.optional = (goal.optional and goal.name not in fixed
                               and goal.name not in block_members and goal.name not in required_before)
            if astronomical and goal.target_id not in sources and (scenario.scenario == "antennaarray" or goal.parameters.get("produces_observations")):
                raise PlannerError("SOURCE_UNAVAILABLE", "Источник цели отсутствует в каталоге")
            if goal.target_id in sources:
                source = sources[goal.target_id]
                action.pointing = unit_direction(*source_coordinates(source)).tolist()
            mode = gds.Mode()
            saved = fixed.get(goal.name)
            mode.duration, mode.resource = saved["duration_s"] if saved else goal.duration_s, 0
            if goal_index in auxiliaries:
                mode.resource = auxiliary_resource
            concurrency.apply_mode(mode, goal, 'spacecraft' if primary_names and goal_index not in auxiliaries else None)
            action.modes = [mode]
            empty_domain = False
            if saved:
                action.windows = [gds.Window(round((saved["start_s"] - origin) / quantum),
                                            math.ceil((saved["start_s"] + saved["duration_s"] - origin) / quantum))]
            else:
                from planner.domain import TimeWindow
                windows = goal.windows or [TimeWindow(name="horizon", start_s=0., end_s=scenario.horizon_s)]
                lower, upper = window.boundary_limits(goal.name) if window else (0., end)
                lower = max(lower, config.get("past_until_s", 0))
                # Окно ограничивает физический конец. Сначала округляется
                # последний допустимый старт, затем добавляется длина в слотах.
                length = math.ceil(goal.duration_s / quantum)
                allowed_windows = []
                for candidate_window in windows:
                    begin, finish = max(candidate_window.start_s, lower), min(candidate_window.end_s, upper)
                    if begin + goal.duration_s > finish:
                        continue
                    first = math.ceil((begin - origin) / quantum)
                    last = math.floor((finish - goal.duration_s - origin) / quantum)
                    if first <= last:
                        allowed_windows.append(gds.Window(first, last + length))
                action.windows = allowed_windows
                if not action.windows:
                    # GDS запрещает Window(0,0); пустой список означает весь
                    # горизонт. Optional omission задаётся нулевой suitability.
                    if not action.optional:
                        raise PlannerError("GOAL_WINDOW_EMPTY", "Обязательная цель не помещается в окна и граничные ограничения", goal=goal.name)
                    empty_domain = True
                    action.windows = [gds.Window(0, horizon)]
            # Предпочтительный старт влияет только на мягкую пригодность.
            preferred = intent.decisions.get("preferred_starts_s", {}).get(goal.name)
            if preferred is not None:
                scale = max(quantum, float(config.get("suitability_time_scale_s", quantum)))
                action.suitability = [math.exp(-min(500., abs(origin + k * quantum - preferred) / scale)) for k in range(horizon)]
            if empty_domain:
                action.suitability = [0.] * horizon
            if goal.name in forced_omit:
                if not action.optional or saved:
                    raise PlannerError("GOAL_OMISSION_FORBIDDEN", "Можно пропустить только свободную optional цель")
                action.suitability = [0.] * horizon
            problem.add_action(action)
        concurrency.install(problem, goals, origin_s=origin, quantum_s=quantum)
        if scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.spacecraft_parallel import install_duplicate_streams
            install_duplicate_streams(problem, goals)
        from planner.plugins.scheduler.formulas import install_formula_constraints, install_precedence
        install_formula_constraints(problem, formulas, goals, origin_s=origin, quantum_s=quantum, trace=trace)
        from planner.plugins.scheduler.preferences import install_preferences
        install_preferences(problem, preferences, goals, origin_s=origin, quantum_s=quantum, window=window, trace=trace)
        ids = {goal.name: i for i, goal in enumerate(goals)}
        all_ids = {goal.name for goal in intent.goals.get_items()}
        for constraint in constraints:
            if constraint.get("kind") == "soft":
                continue
            expression = constraint["expression"]
            if expression.get("kind") == "precedence":
                validate_precedence(constraint, all_ids, sandbox=scenario.sandbox)
                if window and (expression["before"] not in ids or expression["after"] not in ids):
                    continue  # boundary_limits учитывает внешние immutable времена.
                install_precedence(problem, expression, goals, ids, origin_s=origin, quantum_s=quantum)
        from planner.plugins.scheduler.antenna.antenna_visits import install_visit_validator
        install_visit_validator(problem, scenario, goals, origin_s=origin, quantum_s=quantum, window=window)
        wrapper = None
        physical_callbacks = None
        if any(goal.parameters.get("routine_preconditions") for goal in goals):
            from planner.plugins.scheduler.routine_callbacks import duration_guard, nominal_duration
            wrapper = lambda provider: duration_guard(provider, goals, scenario, origin_s=origin)
            if not self.physical_checks:
                problem.set_duration_provider(wrapper(nominal_duration), "routine-time-1.0")
        if dynamics_context is not None:
            dynamics_context.install(problem, operation_wrapper=wrapper)
            physical_callbacks = dynamics_context
            if _callback_report is not None:
                _callback_report['external_dynamics'] = dynamics_context
                _callback_report['counters'] = getattr(dynamics_context, 'counters', {})
        elif self.physical_checks and scenario.scenario == "antennaarray":
            from planner.plugins.scheduler.antenna.antenna_callbacks import install_callbacks
            visibility_trace = SuitabilityTrace(horizon,origin,quantum) if _callback_report is not None else None
            if visibility_trace is not None:
                _callback_report['visibility_trace']=visibility_trace
            counters = install_callbacks(problem, scenario, goals, sources, stations, origin_s=origin, operation_wrapper=wrapper,
                                         visibility_trace=visibility_trace, callback_report=_callback_report, twin=antenna_twin)
            if _callback_report is not None:
                _callback_report["counters"] = counters
        elif self.physical_checks and scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import install_callbacks
            callback_scenario = scenario
            if window:
                callback_scenario = scenario.clone()
                callback_scenario.config["locked_actions"] = list(fixed.values())
            callbacks = install_callbacks(problem, callback_scenario, goals, self.spacecraft_twin, origin_s=origin, prefix=prefix,
                              revalidate_block_configuration=revalidate_block_configuration, planning_quantum_s=quantum,
                              operation_wrapper=wrapper, constraint_goals=intent.goals.get_items(),
                              parallel=bool(auxiliaries), forecast_end_s=end)
            physical_callbacks = callbacks
            if _callback_report is not None:
                if not callbacks.parallel and wrapper is None:
                    _callback_report['greedy_providers'] = ([0.], callbacks.transition, callbacks.operation)
                _callback_report["spacecraft"] = callbacks
                _callback_report["counters"] = callbacks.counters
        elif self.physical_checks:
            raise PlannerError('DYNAMICS_ADAPTER_REQUIRED', 'Для нового сценария нужен адаптер физики к GDS')
        from planner.plugins.scheduler.optimization.network_preferences import install_network_weights
        provider = self.network_weight_provider(intent=intent, goals=tuple(goals), window=window,
            origin_s=origin, quantum_s=quantum, physical_callbacks=physical_callbacks)
        install_network_weights(problem, provider, version=self.spec.implementation_digest)
        if _callback_report is not None:
            _callback_report['network_preferences'] = provider
        return problem, goals

    @measured_search
    def plan(self, intent, *, window=None, revalidate_block_configuration=False, _calibration_choices_bound=False,
             _momentum_choices_bound=False):
        """GDS ищет допустимый фенотип; исчерпание бюджета не доказывает infeasibility задачи."""
        from planner.domain.block_decisions import prepare_block_candidate
        original = intent
        intent, rejected = prepare_block_candidate(intent)
        if rejected is not None:
            return rejected
        if window is not None and intent is not original:
            raise PlannerError('BLOCK_MOVE_WINDOW_INVALID', 'Перенос блока выполняйте отдельным L1 поиском; локальный repair сохраняет protected действия')
        from planner.plugins.scheduler.spacecraft.spacecraft_controls import prepare_controls
        intent = prepare_controls(intent, window)
        if intent.scenario.scenario == "spacecraft" and not _calibration_choices_bound:
            from planner.plugins.scheduler.spacecraft.calibration import (
                calibration_targets,
                plan_calibrations,
            )
            needed = calibration_targets(intent, window)
        elif intent.scenario.scenario == "svlbi" and not _calibration_choices_bound:
            from planner.plugins.scheduler.svlbi_calibration import calibration_targets, plan_calibrations
            needed = calibration_targets(intent, window)
        else:
            needed = []
        if needed:
            if not self.physical_checks:
                raise PlannerError("CALIBRATION_PHYSICS_REQUIRED", "Выбор калибратора требует физической проверки L3")
            return plan_calibrations(self, intent, window=window, revalidate_block_configuration=revalidate_block_configuration)
        if intent.scenario.config.get("momentum_management") is not None and not _momentum_choices_bound:
            from planner.plugins.scheduler.spacecraft.momentum import plan_momentum
            return plan_momentum(self, intent, window=window,
                revalidate_block_configuration=revalidate_block_configuration,
                calibration_choices_bound=_calibration_choices_bound)
        origin = window.start_s if window else 0.
        report = {}
        problem, goals = self.compile(intent, window=window, revalidate_block_configuration=revalidate_block_configuration,
                                      _callback_report=report)
        audit = ProblemAudit()
        try:
            compiled = audit.compile(problem)
        except gds.EmptyDomainError as error:
            from planner.domain import Violation
            return ScheduleCandidate(name=f"infeasible-{intent.name}", scenario=intent.scenario.clone(),
                goals=intent.goals.clone(), blocks=[b.clone() for b in intent.blocks],
                actions=[a.clone() for a in window.preserved] if window else [],
                status="INFEASIBLE", violations=[Violation(name="empty-domain", code="GDS_DOMAIN_EMPTY",
                    message=str(error))],
                diagnostics={"engine": self.spec.to_dict(), "gds_feasible": False,
                    **({"gds_suitability": report["suitability_trace"].report()} if "suitability_trace" in report else {}),
                    **({"gds_visibility": {**report["visibility_trace"].report(),"unit":"°","limit":0.0}} if "visibility_trace" in report else {}),
                    "empty_domain": {"code": error.code, "reason": error.reason,
                                     "action_indices": error.action_indices, "action_ids": error.action_ids},
                    "stop_reason": "empty_required_domain", "gds_grid_cells": problem.horizon * len(goals),
                    "planning_quantum_s": problem.slot_seconds,
                    "search_window_s": [origin, window.end_s if window else intent.scenario.horizon_s]})
        options = gds.SolverOptions()
        options.detailed_traces = False
        options.seed = intent.seed
        for key, value in intent.scenario.config.get("gds", {}).items():
            if not hasattr(options, key):
                raise PlannerError("ENGINE_OPTION_UNKNOWN", "Неизвестный параметр GDS", option=key)
            setattr(options, key, value)
        method = getattr(self, 'solver_method', None)
        initial = []
        if intent.initial_schedule:
            starts = {a.goal_id: a.start_s for a in intent.initial_schedule.actions}
            if intent.initial_schedule.provenance.get('action_schema') == 'predicted-slots' and report.get('greedy_providers'):
                from planner.domain.precedence import snapshot_precedences
                from planner.plugins.scheduler.optimization.initial_assignment import greedy_assignment
                # Preserve actual predicted slots while leaving room for measured station moves.
                # If the late slots exhaust the horizon, keep their order and start at first availability.
                for lower_bounds in (starts, {}):
                    initial = greedy_assignment(compiled, goals, snapshot_precedences(intent.scenario, goals),
                        problem.slot_seconds, providers=report['greedy_providers'], not_before=lower_bounds,
                        order_by_start=starts)
                    if initial:
                        break
            if not initial:
                for action_index, goal in enumerate(goals):
                    columns = compiled.domain_columns(action_index)
                    domain_starts, omitted = memoryview(columns['start']), memoryview(columns['omitted'])
                    candidates = ((abs(origin + start * problem.slot_seconds - starts.get(goal.name, origin)), index)
                                  for index, start in enumerate(domain_starts) if not omitted[index])
                    initial.append(min(candidates, default=(0., 0))[1])
        elif (window is None and method != 'greedy' and any(not g.windows for g in goals)
              and not intent.decisions.get('preferred_starts_s')):
            from planner.domain.precedence import snapshot_precedences
            from planner.plugins.scheduler.optimization.initial_assignment import greedy_assignment
            precedences = snapshot_precedences(intent.scenario, goals)
            callbacks = report.get('spacecraft')
            bounds = {}
            while True:
                if callbacks:
                    callbacks.last_operation_readiness = {}
                initial = greedy_assignment(compiled, goals, precedences, problem.slot_seconds,
                                            providers=report.get('greedy_providers'), not_before=bounds)
                if initial or not callbacks:
                    break
                changes = {name: ready for name, ready in callbacks.last_operation_readiness.items()
                           if ready > bounds.get(name, 0.)}
                if not changes:
                    break
                bounds.update(changes)
        if method in {'greedy', 'min_conflicts'} and report.get('network_preferences') is not None:
            raise PlannerError('GDS_METHOD_UNAVAILABLE', 'Для выбранных сетевых весов требуется сетевой поиск GDS')
        calls = []
        def solve(name, function, *args):
            calls.append(name)
            return audit.solve(name, function, *args)
        if method == 'greedy':
            solved = solve('greedy', gds.greedy, compiled, options)
        elif method == 'min_conflicts':
            solved = solve('min_conflicts', gds.min_conflicts, compiled, initial, options)
        elif method == 'solve_gds' or initial and (intent.initial_schedule is None or report.get('network_preferences') is not None):
            solved = solve('solve_gds', lambda c, o: gds.solve_gds(c, o, initial), compiled, options)
        elif intent.initial_schedule:
            solved = solve('min_conflicts', gds.min_conflicts, compiled, initial, options)
            if not solved.feasible:
                solved = solve('solve_gds', gds.solve_gds, compiled, options)
        else:
            solved = solve('solve_gds', gds.solve_gds, compiled, options)
        actions = [a.clone() for a in window.preserved if a.goal_id not in window.local_goals()] if window else []
        fixed = {item["goal_id"]: item for item in intent.scenario.config.get("locked_actions", [])}
        if window:
            fixed.update({a.goal_id: a.to_dict() for a in window.preserved if a.goal_id in window.local_goals()})
        member_ids = {placement.goal_map[source.goal_id]: (placement.action_map[source.name], placement.name)
                      for placement in intent.blocks
                      for source in flatten_node(placement.node)}
        for placement in solved.placements:
            if placement.omitted:
                continue
            goal = goals[placement.action]
            saved = fixed.get(goal.name)
            if saved:
                # GDS выбирает допустимое окно; полная запись восстанавливается без
                # потери имени, block_id, параметров и длительности выполненного past.
                restored = Action.from_dict(saved)
                restored.start_s = origin + placement.start * problem.slot_seconds
                actions.append(restored)
            else:
                member_name, block_id = member_ids.get(goal.name, (goal.name, None))
                actions.append(Action(name=member_name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                                  start_s=origin + placement.start * problem.slot_seconds, duration_s=goal.duration_s,
                                  resources=goal.resources, parameters=goal.parameters,
                                  locked=False, block_id=block_id))
        candidate_goals = type(intent.goals).from_dict(intent.goals.to_dict())
        if 'external_dynamics' in report:
            context = report['external_dynamics']
            for segment in solved.segments:
                if segment.kind == 'transition' and segment.end > segment.begin:
                    factory = getattr(context, 'transition_action', None)
                    if not callable(factory):
                        raise PlannerError('DYNAMICS_TRANSITION_UNSUPPORTED', 'Ненулевой переход требует transition_action')
                    import inspect
                    options = ({'certificate': segment.metadata.certificate}
                               if 'certificate' in inspect.signature(factory).parameters else {})
                    action, goal = factory(goals[segment.action], origin + segment.begin, segment.end - segment.begin, **options)
                    actions.append(action)
                    candidate_goals.add(goal)
        elif intent.scenario.scenario in ("spacecraft", "svlbi"):
            from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import (
                goal_for_transition,
                transition_action,
            )
            for segment in solved.segments:
                if segment.kind == "transition" and segment.end > segment.begin:
                    action = transition_action(goals[segment.action], origin + segment.begin, segment.end - segment.begin,
                                               intent.scenario.config)
                    actions.append(action)
                    candidate_goals.add(goal_for_transition(action))
            from planner.plugins.scheduler.spacecraft.spacecraft_controls import idle_hold_actions
            for hold in idle_hold_actions(actions, intent.scenario.config, start_s=origin,
                                          end_s=window.end_s if window else intent.scenario.horizon_s):
                actions.append(hold)
                candidate_goals.add(goal_for_transition(hold))
        from planner.plugins.scheduler.optimization.search_view import search_view
        recorded = search_view(problem, compiled, goals, solved, calls, origin)
        actions.sort(key=lambda action: action.start_s)
        candidate = ScheduleCandidate(name=f"plan-{intent.name}", scenario=intent.scenario.clone(), goals=candidate_goals,
                                      blocks=[b.clone() for b in intent.blocks],
                                      actions=actions, repaired_decisions={**deepcopy(intent.decisions),
                                          "preferred_starts_s": {a.goal_id: a.start_s for a in actions}},
                                      diagnostics={"engine": self.spec.to_dict(), "gds_feasible": solved.feasible, "solver_calls": calls,
                                                   "gds_search_view": recorded,
                                                   **({"gds_visibility": {**report["visibility_trace"].report(),"unit":"°","limit":0.0}} if "visibility_trace" in report else {}),
                                                   **({"gds_suitability": report["suitability_trace"].report()} if "suitability_trace" in report else {}),
                                                   "stop_reason": solved.stop_reason, "iterations": solved.iterations,
                                                   "search_window_s": [origin, window.end_s if window else intent.scenario.horizon_s],
                                                   "planning_quantum_s": problem.slot_seconds,
                                                   "gds_grid_cells": problem.horizon * len(goals),
                                                   "segments": [{"kind": s.kind, "start_s": origin + s.begin, "end_s": origin + s.end,
                                                                 "certificate": s.metadata.certificate,
                                                                 **({"physical_duration_s": s.metadata.seconds,
                                                                     "reserved_duration_s": math.ceil(s.metadata.seconds / problem.slot_seconds) * problem.slot_seconds,
                                                                     "duration_basis": "confirmed_grid_deadline"} if s.kind == "transition" else {})}
                                                                for s in solved.segments]})
        if "spacecraft" in report:
            for segment in candidate.diagnostics["segments"]:
                measurement = report["spacecraft"].transition_measurements.get(segment["certificate"])
                if segment["kind"] == "transition" and measurement is not None:
                    segment.update(physical_duration_s=measurement["native_reported_duration_s"],
                                   duration_basis=measurement["measurement_source"],
                                   native_duration=measurement)
        if "spacecraft" in report:
            report["spacecraft"].assert_model_unchanged()
        if 'external_dynamics' in report:
            guard = getattr(report['external_dynamics'], 'assert_model_unchanged', None)
            if callable(guard):
                guard()
        checked = check_schedule(candidate, dynamics=self.physical_checks, twin=self._selected_twin,
                                 spacecraft_twin=self.spacecraft_twin if self._selected_twin is None else None,
                                 revalidate_block_configuration=revalidate_block_configuration)
        if "spacecraft" in report:
            probes = report["spacecraft"]
            # Это предложения следующего поиска, не сертификат нового плана:
            # разные prefix могут иметь разные Δv. Финальный L3 обязателен.
            checked.diagnostics.update(physical_probe_violation_codes=sorted(probes.violation_codes),
                physical_duration_hints=dict(probes.duration_hints),
                unconfirmed_probe_statuses=sorted(probes.unconfirmed_statuses),
                native_prefix_evaluations=probes.native_evaluations)
        if 'external_dynamics' in report:
            describe = getattr(report['external_dynamics'], 'diagnostics', None)
            if callable(describe):
                checked.diagnostics['external_dynamics'] = describe()
        if not solved.feasible and checked.status == "FEASIBLE":
            checked.status, checked.checked_hash = "TIMEOUT", None
        preference_provider = report.get('network_preferences')
        if preference_provider is not None and hasattr(preference_provider, 'report'):
            final_preferences = None
            if solved.feasible:
                final_preferences = preference_provider.evaluate(compiled, solved.assignment)
                audit.cache_delta()
                if final_preferences is None and checked.status == 'FEASIBLE':
                    raise PlannerError('SOFT_PHYSICS_UNAVAILABLE', 'Не подтверждён полный прогноз для выбранных предпочтений')
                preference_provider.cost(final_preferences, complete=True)
            checked.diagnostics['network_preferences'] = {**preference_provider.report(),
                                                          'final_conditional_metrics': final_preferences}
        return checked

    @measured_search
    def repair(self, schedule, feedback, *, window_s=None, goal_ids=None, revalidate_block_configuration=False, quantum_s=None):
        """Ручной план служит стартом min-conflicts; новые durations входят в goals."""
        past = schedule.scenario.config.get("past_until_s", 0)
        if window_s is not None and (not isinstance(window_s, (list, tuple)) or len(window_s) != 2):
            raise PlannerError("PLANNING_WINDOW_INVALID", "window_s содержит начало и конец в секундах")
        fixed = [a for a in schedule.actions if a.locked or a.start_s < past]
        fixed_ids = {a.goal_id for a in fixed}
        from planner.plugins.scheduler.window import PlanningWindow
        if quantum_s is not None and window_s is None:
            raise PlannerError("PLANNING_WINDOW_INVALID", "Локальный шаг требует window_s")
        window = PlanningWindow.prepare(schedule, *window_s, goal_ids=goal_ids, quantum_s=quantum_s) if window_s is not None else None
        preserved_ids = {a.goal_id for a in window.preserved} if window else set()
        goals = type(schedule.goals)(name=schedule.goals.name)
        for goal in schedule.goals.get_items():
            # Свободные автопереходы строятся заново, frozen/past остаются явными.
            if not (goal.parameters.get("generated_transition") or goal.parameters.get("generated_idle_hold")) or goal.name in fixed_ids | preserved_ids:
                goals.add(goal.clone())
        for name, duration in feedback.realized_durations.items():
            if window and name in preserved_ids and duration > schedule.goals.get(name).duration_s + 1e-8:
                raise PlannerError("WINDOW_FEEDBACK_OUTSIDE", "Feedback требует расширить окно поиска до затронутой цели", goal=name)
            if name in fixed_ids and duration > next(a.duration_s for a in fixed if a.goal_id == name) + 1e-8:
                raise PlannerError("LOCKED_PLAN", "Feedback требует изменить длительность зафиксированного действия", goal=name)
            if name not in {goal.name for goal in goals.get_items()}:
                if name not in {goal.name for goal in schedule.goals.get_items()
                                if goal.parameters.get("generated_transition") or goal.parameters.get("generated_idle_hold")}:
                    raise PlannerError("FEEDBACK_GOAL_UNKNOWN", "Feedback ссылается на неизвестную цель", goal=name)
                continue  # этот свободный автопереход будет рассчитан заново
            goals.get(name).duration_s = max(goals.get(name).duration_s, duration)
        scenario = schedule.scenario.clone()
        scenario.config = dict(scenario.config, locked_actions=[a.to_dict() for a in fixed])
        # Locked windows становятся hard domains; immutable past тоже фиксируется.
        from planner.domain import TimeWindow
        for action in schedule.actions:
            if action.locked or action.start_s < scenario.config.get("past_until_s", 0):
                goal = goals.get(action.goal_id)
                goal.windows = [TimeWindow(name="locked", start_s=action.start_s, end_s=action.get_end_s())]
        from planner.domain.plans import schedule_approximation
        # A goal-order policy predicts a permutation. Its decoder timestamps only
        # describe the structural prefix. Use the twin to place that permutation.
        order = [action.goal_id for action in schedule.actions]
        order_only = (schedule.provenance.get('action_schema') == 'goal-order-1.0'
                      and window is None and not fixed and not schedule.blocks
                      and not any(g.windows for g in goals.get_items())
                      and len(order) == len(goals.items) and set(order) == set(goals.items))
        if order_only:
            ordered_goals = type(goals)(name=goals.name)
            for name in order:
                ordered_goals.add(goals.get(name))
            goals = ordered_goals
        intent = ExperimentIntent(name=f"repair-{schedule.name}", scenario=scenario, goals=goals,
                                  decisions=schedule.repaired_decisions, seed=scenario.seed,
                                  initial_schedule=None if order_only else schedule_approximation(schedule),
                                  blocks=[b.clone() for b in schedule.blocks])
        slot_prediction = schedule.provenance.get('decision_proposal')
        if (not order_only and isinstance(slot_prediction, dict)
                and slot_prediction.get('mode') == 'return_conditioned_slots'
                and isinstance(slot_prediction.get('fallback'), dict) and slot_prediction['fallback'].get('used') is False
                and scenario.scenario == 'antennaarray' and window is None and not fixed and not schedule.blocks
                and not any(g.windows for g in goals.get_items())
                and len(order) == len(goals.items) and set(order) == set(goals.items)):
            intent.initial_schedule.provenance['action_schema'] = 'predicted-slots'
        result = self.plan(intent, window=window, revalidate_block_configuration=revalidate_block_configuration)
        result.parent_ref = schedule.name
        from planner.domain.plans import schedule_hash
        result.diagnostics['repair_receipt'] = {'operation': 'repair',
            'input_schedule_hash': schedule_hash(schedule), 'result_schedule_hash': schedule_hash(result)}
        return result
