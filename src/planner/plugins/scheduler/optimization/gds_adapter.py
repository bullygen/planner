"""L2, общий adapter antennaarray/spacecraft/svlbi к public asc-gds API.

Компиляция окон/ресурсов и вызов solver общие. Физические callbacks разделены
по сценариям: antenna/tracking/callbacks.py отвечает только за наземные приводы.
Наличие структурного GDS расписания само по себе не подтверждает динамику КА.
"""

import math
from decimal import Decimal
from copy import deepcopy
from typing import ClassVar

import gds

from planner.domain import Action, ExperimentIntent, ScheduleCandidate
from planner.domain.hierarchy import flatten_node
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import source_coordinates, unit_direction
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.statistics import ProblemAudit, measured_search
from planner.runtime.engines.implementation import engine_spec, implementation_manifest


class GdsScheduler:
    """Поиск GDS и независимое подтверждение результата после декодирования."""

    SCENARIOS = ('antennaarray', 'spacecraft', 'svlbi')
    IMPLEMENTATION_FILES: ClassVar = {"contiguous": "contiguous.py", "dynamics_contract": '../../../ports/dynamics.py',
                            'antenna_instruments': '../../experiment/antenna/instruments.py',
                            'instrument_measurement_contract': '../../../domain/simulation/science.py',
                            "dynamic_result_contract": '../../../domain/simulation/dynamics.py',
                            "routine_guard": '../constraints/routine_callbacks.py', "routine_contract": '../../../domain/simulation/routines.py',
                            "receiver_bands": '../../../physics/instrumentation/instrument_bands.py',
                            "calibration_frequencies": '../../science/astrometry/flux/calibration_updates.py',
                            "ground_acquisition": "../../twin/antenna/ground_drive.py",
                            "orbit_sampling": "../../../physics/astrometry/ariadna_sampling.py",
                            "ground_array": '../../science/astrometry/ground_array.py',
                            "recovery_data": '../../twin/spacecraft/faults/recovery.py',
                            "dump_requirements": '../../twin/spacecraft/faults/dump_failures.py',
                            "propulsion_contract": '../../../physics/spacecraft/propulsion.py',
                            "soft_preferences": '../constraints/preferences.py', "preference_contract": '../../../domain/preferences.py',
                            "network_preferences": 'network_preferences.py',
                            "search_evidence": 'search_view.py',
                            "spacecraft_preferences": '../spacecraft/scoring/preferences.py',
                            "spacecraft_preference_metrics": '../spacecraft/scoring/metrics.py',
                            "spacecraft_preference_policy": '../spacecraft/scoring/contract.py',
                            'program_labels': '../spacecraft/program/labels.py',
                            "formula_language": '../../../domain/rules/expressions.py',
                            "planning_window": '../window.py', "checker": '../checker.py', "plan_validation": '../../../domain/plans/__init__.py',
                            "hard_formulas": '../constraints/formulas.py', "formula_contract": '../../../domain/formula_constraints.py',
                            'goal_references': '../../../domain/rules/goal_references.py',
                            "precedence_contract": '../../../domain/precedence.py',
                            "block_decisions": '../../../domain/block_decisions.py', "hierarchy": '../../../domain/hierarchy.py',
                            "block_model": '../../../domain/models.py',
                            "conditions": '../../../domain/simulation/routine_conditions.py', "antenna_callbacks": '../antenna/tracking/callbacks.py',
                            "axis_limits": "../antenna/tracking/axis_limits.py",
                            "observation_goal": '../../experiment/spacecraft/observation_goal.py',
                            "observation_predicates": '../spacecraft/program/predicates.py',
                            "observation_condition_groups": '../../../domain/rules/observation_conditions.py',
                            "spacecraft_callbacks": '../spacecraft/dynamics/callbacks.py', "antenna_conditions": '../../twin/antenna/tracking/routines.py',
                            "transition_evidence": '../../twin/spacecraft/telemetry/transition.py',
                            "spacecraft_controls": '../spacecraft/dynamics/controls.py',
                            "concurrent_resources": '../constraints/concurrent_resources.py',
                            "resource_contract": '../../../domain/plans/concurrent_resources.py',
                            "spacecraft_parallel": '../spacecraft/program/parallel.py',
                            "downlink_streams": '../../twin/spacecraft/radio/downlink.py',
                            "downlink_goals": '../spacecraft/program/downlink.py',
                            'calibration_catalogue': '../../../physics/astrometry/calibration.py',
                            "spacecraft_calibration": '../spacecraft/calibrations/options.py',
                            "svlbi_calibration": '../spacecraft/calibrations/interferometry.py',
                            "svlbi_sequence": '../spacecraft/observation_sequence.py',
                            "svlbi_receivers": '../../twin/spacecraft/radio/receiver_modes.py',
                            "roll_contract": '../spacecraft/calibrations/roll.py',
                            "antenna_counters": '../../../physics/antenna/antenna_counters.py',
                            "antenna_geometry": '../../../physics/antenna/antenna.py', "horizon_mask": '../../../physics/antenna/antenna_horizon.py',
                            "antenna_visits": '../antenna/tracking/visits.py', "visit_rules": '../antenna/antenna_visit_rules.py'}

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

    @staticmethod
    def derived_goals(source):
        """Only automatic controls and the selected calibrator pair can be replaced."""
        from planner.plugins.scheduler.spacecraft.dynamics.controls import generated_control
        derived = set()
        for goal in source.goals.get_items():
            params = goal.parameters
            if generated_control(goal) or params.get('generated_momentum_dump') or params.get('calibrates_goal_id'):
                derived.add(goal.name)
            if goal.kind == 'calibration_scan' and params.get('calibration_request'):
                derived.add(goal.name)
                if params.get('service_goal_id'):
                    derived.add(params['service_goal_id'])
        return derived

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

    def twin_for(self, scenario):
        """Старый аргумент spacecraft_twin действует только для КА."""
        return self.spacecraft_twin if scenario.scenario in ('spacecraft', 'svlbi') else self._selected_twin

    def provenance_inputs(self):
        """Код внешнего связующего модуля участвует в происхождении оценок."""
        if self.dynamics_adapter is None:
            return {'dynamics_adapter': None}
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
        from planner.plugins.scheduler.spacecraft.scoring.preferences import SpacecraftPreferenceProvider
        if physical_callbacks is None:
            raise PlannerError('PHYSICAL_MODEL_REQUIRED', 'Ресурсные предпочтения требуют подключённой модели КА')
        return SpacecraftPreferenceProvider(physical_callbacks, quantum_s=quantum_s, window=window)

    def compile(self, intent, *, window=None, revalidate_block_configuration=False, _callback_report=None, _execution_order=False):
        """Компилировать кандидатов в сетку GDS; domain physics остаётся за callback."""
        from planner.domain.block_decisions import prepare_block_starts
        original = intent
        intent = prepare_block_starts(intent)
        if window is not None and intent is not original:
            raise PlannerError('BLOCK_MOVE_WINDOW_INVALID', 'Перенос блока выполняйте отдельным L1 поиском; локальный repair сохраняет protected действия')
        from planner.plugins.scheduler.spacecraft.dynamics.controls import prepare_controls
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
            if self._selected_twin is None and scenario.profile.twin not in ('', 'antenna'):
                raise PlannerError('SCHEDULER_BINDING_REQUIRED', 'Сначала свяжите L2 с выбранным цифровым двойником')
            antenna_twin = self._selected_twin if self._selected_twin is not None else AntennaTwin()
        from planner.plugins.scheduler.spacecraft.scoring.contract import validate as validate_preferences
        source_goals = intent.goals.get_items()
        validate_preferences(scenario, source_goals)
        from planner.plugins.scheduler.spacecraft.program.labels import validate as validate_programs
        validate_programs(scenario, source_goals)
        from planner.domain.simulation.routines import validate_routine_bindings
        validate_routine_bindings(intent)
        if scenario.scenario == 'spacecraft':
            from planner.plugins.scheduler.spacecraft.program.predicates import validate_predicate_bindings
            validate_predicate_bindings(scenario, source_goals, intent.blocks)
        from planner.domain.preferences import soft_preferences
        preferences = soft_preferences(scenario, source_goals, intent.blocks)
        from planner.domain.formula_constraints import block_formulas, snapshot_formulas
        formulas = snapshot_formulas(scenario, source_goals) + block_formulas(scenario, intent.blocks)
        from planner.domain.precedence import block_precedences, snapshot_precedences, validate_precedence
        snapshot_precedences(scenario, source_goals)
        nested_precedences = block_precedences(scenario, intent.blocks)
        # Проверить физический каталог до создания native сетки/состояния GDS.
        astronomical = scenario.scenario in {'antennaarray', 'spacecraft', 'svlbi'}
        source_rows = config['sources'] if astronomical else []
        for source in source_rows:
            source_coordinates(source)
        if scenario.scenario == "antennaarray":
            from planner.plugins.twin.antenna.tracking.execution import execution_checkpoint
            checkpoint = execution_checkpoint(scenario)
            if checkpoint and (window is None or window.start_s < checkpoint["resume_s"]):
                raise PlannerError("ANTENNA_EVENT_WINDOW_INVALID", "Для событийного продолжения нужно окно после окончания торможения", resume_s=checkpoint["resume_s"])
        quantum = window.quantum_s if window else scenario.time_quantum_s
        origin = window.start_s if window else 0.
        end = window.end_s if window else scenario.horizon_s
        selected_goals = window.local_goals() if window else None
        horizon = math.floor((end - origin) / quantum)
        from planner.plugins.scheduler.constraints.preferences import SuitabilityTrace
        trace = SuitabilityTrace(horizon, origin, quantum) if _callback_report is not None else None
        if trace is not None:
            _callback_report['suitability_trace'] = trace
        goals = [goal.clone() for goal in source_goals if selected_goals is None or goal.name in selected_goals]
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
        all_ids = intent.goals.get_all().keys()
        if forced_omit - all_ids:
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
        if scenario.scenario == "svlbi":
            from planner.physics.astrometry.calibration import resolved_sources
            sources = resolved_sources(scenario)
        else:
            sources = {s["source_id"]: s for s in source_rows}
        constraints = list(config.get("constraints", [])) + nested_precedences
        if _execution_order and window is None:
            declared = intent.provenance.get('system_program', {}).get('goal_declaration_order', ())
            positions = {key: i for i, key in enumerate(declared)}
            if positions:
                goals.sort(key=lambda g: positions.get(g.name, len(positions)))
        block_members = {key for block in intent.blocks for key in block.goal_map.values()}
        if scenario.scenario == "spacecraft":
            from planner.plugins.scheduler.spacecraft.calibrations.options import (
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
                forecast_end_s=end, constraint_goals=source_goals)
            state = getattr(dynamics_context, 'initial_state', None)
            name = getattr(dynamics_context, 'resource_name', None)
            if (not callable(getattr(dynamics_context, 'install', None)) or
                    not isinstance(state, (list, tuple)) or not state or
                    any(type(value) not in (int, float) or not math.isfinite(value) for value in state) or
                    not isinstance(name, str) or not name.strip()):
                raise PlannerError('DYNAMICS_ADAPTER_INVALID', 'Контексту нужны install, имя ресурса и конечное initial_state')
            resource.initial_state, resource.name = list(state), name
        elif scenario.scenario == "antennaarray":
            from planner.plugins.scheduler.antenna.tracking.callbacks import scheduler_state_vector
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
        from planner.plugins.scheduler.constraints.concurrent_resources import GdsConcurrentResources
        auxiliaries, auxiliary_resource = set(), None
        primary_names = {}
        if scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.program.parallel import auxiliary, validate_auxiliary
            if 'concurrent_actions' in config:
                from planner.plugins.scheduler.spacecraft.program.parallel import validate_lanes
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
        from planner.plugins.scheduler.constraints.formulas import precedence_bounds
        earliest, deadlines = {}, {}
        if self.physical_checks and scenario.scenario == 'svlbi' and dynamics_context is None:
            from inspect import unwrap
            from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
            model = unwrap(self.spacecraft_twin)
            if model is None or type(model) is SoapTwin:
                if window is None and config.get('ground_drive'):
                    from planner.plugins.twin.antenna.ground_drive import first_ground_acquisition
                    earliest = first_ground_acquisition(scenario, goals, sources, getattr(model, 'ground_twin', None))
                science = config.get('science', {})
                delay = science.get('delay_model') or {}
                source_setting = {'visibility': 'sky_model', 'uv_geometry': 'geometry'}.get(scenario.profile.observation)
                if source_setting and isinstance(delay, dict) and delay.get('engine') == 'ariadna':
                    from planner.physics.astrometry.ariadna_sampling import orbit_sampling_offsets
                    target = science.get(source_setting, {}).get('source_id')
                    for goal in goals:
                        if goal.kind == 'science_scan' and goal.target_id == target:
                            left, right = orbit_sampling_offsets(goal.duration_s, delay.get('block_s', 60.), delay.get('sample_s', 6.))
                            earliest[goal.name] = max(earliest.get(goal.name, 0.), -left)
                            deadlines[goal.name] = scenario.horizon_s - right + goal.duration_s
        bounds = (precedence_bounds(goals, constraints, scenario.horizon_s, earliest=earliest, deadlines=deadlines)
                  if not window and (constraints or earliest or deadlines) else {})
        limits = window.boundary_limits_for(g.name for g in goals if g.name not in fixed) if window else {}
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
                fixed_slot = round((saved["start_s"] - origin) / quantum)
                action.windows = [gds.Window(fixed_slot, fixed_slot + gds.duration_slots(saved["duration_s"], quantum))]
            else:
                from planner.domain import TimeWindow
                windows = goal.windows or [TimeWindow(name="horizon", start_s=0., end_s=scenario.horizon_s)]
                lower, upper = limits.get(goal.name, (0., end))
                if goal.name in bounds:
                    first, last = bounds[goal.name]
                    lower, upper = max(lower, first), min(upper, last + goal.duration_s)
                lower = max(lower, config.get("past_until_s", 0), earliest.get(goal.name, 0.))
                upper = min(upper, deadlines.get(goal.name, end))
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
            if empty_domain:
                action.suitability = [0.] * horizon
            if goal.name in forced_omit:
                if not action.optional or saved:
                    raise PlannerError("GOAL_OMISSION_FORBIDDEN", "Можно пропустить только свободную optional цель")
                action.suitability = [0.] * horizon
            problem.add_action(action)
        concurrency.install(problem, goals, origin_s=origin, quantum_s=quantum)
        if scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.program.parallel import install_duplicate_streams
            install_duplicate_streams(problem, goals)
        from planner.plugins.scheduler.constraints.formulas import install_formula_constraints, install_precedence
        install_formula_constraints(problem, formulas, goals, origin_s=origin, quantum_s=quantum, trace=trace)
        from planner.plugins.scheduler.constraints.preferences import install_preferences
        install_preferences(problem, preferences, goals, origin_s=origin, quantum_s=quantum, window=window, trace=trace)
        ids = {goal.name: i for i, goal in enumerate(goals)}
        for constraint in constraints:
            if constraint.get("kind") == "soft":
                continue
            expression = constraint["expression"]
            if expression.get("kind") == "precedence":
                validate_precedence(constraint, all_ids, sandbox=scenario.sandbox)
                if window and (expression["before"] not in ids or expression["after"] not in ids):
                    continue  # boundary_limits учитывает внешние immutable времена.
                install_precedence(problem, expression, goals, ids, origin_s=origin, quantum_s=quantum)
        from planner.plugins.scheduler.antenna.tracking.visits import install_visit_validator
        install_visit_validator(problem, scenario, goals, origin_s=origin, quantum_s=quantum, window=window)
        wrapper = None
        physical_callbacks = None
        if any(goal.parameters.get("routine_preconditions") for goal in goals):
            from planner.plugins.scheduler.constraints.routine_callbacks import duration_guard, nominal_duration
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
            from planner.plugins.scheduler.antenna.tracking.callbacks import install_callbacks
            visibility_trace = SuitabilityTrace(horizon,origin,quantum) if _callback_report is not None else None
            if visibility_trace is not None:
                _callback_report['visibility_trace']=visibility_trace
            if window is None and type(antenna_twin) is AntennaTwin and not antenna_twin.trajectories:
                from planner.plugins.scheduler.antenna.tracking.axis_limits import install_axis_limits
                from planner.physics.astrometry.geometry import eop_values
                install_axis_limits(problem, goals, stations, sources, epoch=scenario.epoch_utc,
                                    eop=eop_values(config), origin=origin, quantum=quantum,
                                    max_pair_cells=config.get("max_gds_grid_cells", 2_000_000))
            counters = install_callbacks(problem, scenario, goals, sources, stations, origin_s=origin, operation_wrapper=wrapper,
                                         visibility_trace=visibility_trace, twin=antenna_twin)
            if _callback_report is not None:
                _callback_report["antenna_twin"] = antenna_twin
                _callback_report["counters"] = counters
        elif self.physical_checks and scenario.scenario in {'spacecraft', 'svlbi'}:
            from planner.plugins.scheduler.spacecraft.dynamics.callbacks import install_callbacks
            callback_scenario = scenario
            if window:
                callback_scenario = scenario.clone()
                callback_scenario.config["locked_actions"] = list(fixed.values())
            callbacks = install_callbacks(problem, callback_scenario, goals, self.spacecraft_twin, origin_s=origin, prefix=prefix,
                              revalidate_block_configuration=revalidate_block_configuration, planning_quantum_s=quantum,
                              operation_wrapper=wrapper, constraint_goals=source_goals,
                              parallel=bool(auxiliaries), forecast_end_s=end)
            physical_callbacks = callbacks
            if _callback_report is not None:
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
            _callback_report['has_preferences'] = bool(preferences)
        return problem, goals

    @measured_search
    def plan(self, intent, *, window=None, revalidate_block_configuration=False, _calibration_choices_bound=False,
             _momentum_choices_bound=False, _model_order=()):
        """GDS ищет допустимый фенотип; исчерпание бюджета не доказывает infeasibility задачи."""
        from planner.domain.block_decisions import prepare_block_candidate
        original = intent
        intent, rejected = prepare_block_candidate(intent)
        if rejected is not None:
            return rejected
        if window is not None and intent is not original:
            raise PlannerError('BLOCK_MOVE_WINDOW_INVALID', 'Перенос блока выполняйте отдельным L1 поиском; локальный repair сохраняет protected действия')
        from planner.plugins.scheduler.spacecraft.dynamics.controls import prepare_controls
        intent = prepare_controls(intent, window)
        if intent.scenario.scenario == "spacecraft" and not _calibration_choices_bound:
            from planner.plugins.scheduler.spacecraft.calibrations.planning import (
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
            return plan_calibrations(self, intent, targets=needed, window=window,
                                     revalidate_block_configuration=revalidate_block_configuration)
        if intent.scenario.config.get("momentum_management") is not None and not _momentum_choices_bound:
            from planner.plugins.scheduler.spacecraft.dynamics.momentum import plan_momentum
            # Разгрузка и стабилизация не добавляют наблюдений для калибровки.
            return plan_momentum(self, intent, window=window,
                revalidate_block_configuration=revalidate_block_configuration,
                calibration_choices_bound=True)
        origin = window.start_s if window else 0.
        report = {}
        problem, goals = self.compile(intent, window=window, revalidate_block_configuration=revalidate_block_configuration,
                                      _callback_report=report, _execution_order=True)
        if _model_order:
            indices = {goal.name:i for i,goal in enumerate(goals)}
            for previous, following in zip(_model_order, _model_order[1:]):
                problem.add_precedence(gds.Precedence(indices[previous], indices[following], 0, -1))
        audit = ProblemAudit()
        try:
            compiled = audit.compile(problem)
        except gds.EmptyDomainError as error:
            from planner.domain import Violation
            return ScheduleCandidate(name=f"infeasible-{intent.name}", scenario=intent.scenario.clone(),
                goals=intent.goals.clone(), blocks=[b.clone() for b in intent.blocks],
                actions=[a.clone() for a in window.preserved] if window else [],
                status="INFEASIBLE", violations=[Violation(name="empty-domain", code="0469_GDS_DOMAIN_EMPTY",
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
        if getattr(self, '_repairing', False) and intent.initial_schedule:
            from planner.plugins.scheduler.optimization.search_view import assignment_for_schedule
            initial = assignment_for_schedule(compiled, goals, intent.initial_schedule, problem.slot_seconds, origin)
        if method in {'greedy', 'min_conflicts'} and report.get('network_preferences') is not None:
            raise PlannerError('GDS_METHOD_UNAVAILABLE', 'Для выбранных сетевых весов требуется сетевой поиск GDS')
        calls = []
        def solve(name, function, *args):
            calls.append(name)
            return audit.solve(name, function, *args)
        grouped = None
        # A combined action has no placement or pair callbacks for its members.
        if (method in (None, 'solve_gds', 'greedy') and not initial and window is None
                and not _model_order and not report.get('network_preferences') and not report.get('has_preferences')):
            from planner.plugins.scheduler.optimization.contiguous import contiguous_problem
            grouped = contiguous_problem(problem, compiled, goals, intent.scenario.config.get('constraints', []))
        if grouped is not None:
            group_problem, expand = grouped
            group_audit = ProblemAudit()
            group_compiled = group_audit.compile(group_problem)
            name, solver = ('greedy', gds.greedy) if method == 'greedy' else ('solve_gds', gds.solve_gds)
            calls.append(name)
            try:
                search_result = group_audit.solve(name, solver, group_compiled, options)
                solved = compiled.evaluate_summary(expand(search_result.placements))
            finally:
                audit.cache_delta()
        elif method == 'greedy':
            solved = solve('greedy', gds.greedy, compiled, options)
        elif method == 'min_conflicts':
            solved = solve('min_conflicts', gds.min_conflicts, compiled, initial, options)
        elif initial and (method == 'solve_gds' or report.get('network_preferences') is not None
                          or window is None and -1 not in initial):
            solved = solve('solve_gds', lambda c, o: gds.solve_gds(c, o, initial), compiled, options)
        elif initial:
            solved = solve('min_conflicts', gds.min_conflicts, compiled, initial, options)
            if not solved.feasible:
                solved = solve('solve_gds', gds.solve_gds, compiled, options)
        else:
            solved = solve('solve_gds', gds.solve_gds, compiled, options)
        if grouped is None:
            search_result = solved
        spacecraft = report.get('spacecraft')
        if not solved.feasible and spacecraft is not None and spacecraft.budget_error is not None:
            raise spacecraft.budget_error
        actions = []
        fixed = {item["goal_id"]: item for item in intent.scenario.config.get("locked_actions", [])}
        if window:
            local = window.local_goals()
            for action in window.preserved:
                if action.goal_id in local:
                    fixed[action.goal_id] = action.to_dict()
                else:
                    actions.append(action.clone())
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
                restored.start_s = float(Decimal(str(origin)) + placement.start * Decimal(str(problem.slot_seconds)))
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
            from planner.plugins.scheduler.spacecraft.dynamics.callbacks import (
                goal_for_transition,
                transition_action,
            )
            for segment in solved.segments:
                if segment.kind == "transition" and segment.end > segment.begin:
                    action = transition_action(goals[segment.action], origin + segment.begin, segment.end - segment.begin,
                                               intent.scenario.config)
                    actions.append(action)
                    candidate_goals.add(goal_for_transition(action))
            from planner.plugins.scheduler.spacecraft.dynamics.controls import idle_hold_actions
            for hold in idle_hold_actions(actions, intent.scenario.config, start_s=origin,
                                          end_s=window.end_s if window else intent.scenario.horizon_s):
                actions.append(hold)
                candidate_goals.add(goal_for_transition(hold))
        from planner.plugins.scheduler.optimization.search_view import search_view
        recorded = search_view(problem, compiled, goals, solved, calls, origin)
        actions.sort(key=lambda action: action.start_s)
        candidate = ScheduleCandidate(name=f"plan-{intent.name}", scenario=intent.scenario.clone(), goals=candidate_goals,
                                      blocks=[b.clone() for b in intent.blocks],
                                      actions=actions, repaired_decisions=deepcopy(intent.decisions),
                                      diagnostics={"engine": self.spec.to_dict(), "gds_feasible": solved.feasible, "solver_calls": calls,
                                                   "gds_search_view": recorded,
                                                   **({"gds_visibility": {**report["visibility_trace"].report(),"unit":"°","limit":0.0}} if "visibility_trace" in report else {}),
                                                   **({"gds_suitability": report["suitability_trace"].report()} if "suitability_trace" in report else {}),
                                                   "stop_reason": search_result.stop_reason, "iterations": search_result.iterations,
                                                   **({'contiguous_actions':[a.name for a in group_problem.actions]} if grouped is not None else {}),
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
        checked = check_schedule(candidate, dynamics=self.physical_checks,
                                 twin=report.get("antenna_twin", self.twin_for(candidate.scenario)),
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
        """Передать исходные размещения в GDS и учесть измеренные длительности."""
        past = schedule.scenario.config.get("past_until_s", 0)
        if window_s is not None and (not isinstance(window_s, (list, tuple)) or len(window_s) != 2):
            raise PlannerError("PLANNING_WINDOW_INVALID", "window_s содержит начало и конец в секундах")
        fixed = [a for a in schedule.actions if a.locked or a.start_s < past]
        # При повторе цели сверяем длительность с первым закреплённым действием.
        fixed_durations = {a.goal_id: a.duration_s for a in reversed(fixed)}
        from planner.plugins.scheduler.window import PlanningWindow
        if quantum_s is not None and window_s is None:
            raise PlannerError("PLANNING_WINDOW_INVALID", "Локальный шаг требует window_s")
        window = PlanningWindow.prepare(schedule, *window_s, goal_ids=goal_ids, quantum_s=quantum_s) if window_s is not None else None
        preserved_ids = {a.goal_id for a in window.preserved} if window else set()
        from planner.plugins.scheduler.spacecraft.dynamics.controls import generated_control
        goals = type(schedule.goals)(name=schedule.goals.name)
        goals.add([g for g in schedule.goals.get_items()
                   if g.name in fixed_durations or g.name in preserved_ids or not generated_control(g)])
        for name, duration in feedback.realized_durations.items():
            if name in preserved_ids and duration > schedule.goals.get(name).duration_s + 1e-8:
                raise PlannerError("WINDOW_FEEDBACK_OUTSIDE", "Feedback требует расширить окно поиска до затронутой цели", goal=name)
            if name in fixed_durations and duration > fixed_durations[name] + 1e-8:
                raise PlannerError("LOCKED_PLAN", "Feedback требует изменить длительность зафиксированного действия", goal=name)
            goal = goals.get_all().get(name)
            if goal is not None:
                goal.duration_s = max(goal.duration_s, duration)
            elif name not in schedule.goals.get_all():
                raise PlannerError("FEEDBACK_GOAL_UNKNOWN", "Feedback ссылается на неизвестную цель", goal=name)
        scenario = schedule.scenario.clone()
        scenario.config = dict(scenario.config, locked_actions=[a.to_dict() for a in fixed])
        # Locked windows становятся hard domains; immutable past тоже фиксируется.
        from planner.domain import TimeWindow
        for action in fixed:
            goal = goals.get(action.goal_id)
            goal.windows = [TimeWindow(name="locked", start_s=action.start_s, end_s=action.get_end_s())]
        from planner.domain.plans import schedule_approximation
        # A goal-order policy predicts a permutation. Its decoder timestamps only
        # describe the structural prefix. Use the twin to place that permutation.
        order = [action.goal_id for action in schedule.actions]
        predicted_order = schedule.provenance.get('action_schema') == 'goal-order-1.0'
        order_only = (predicted_order and window is None and not fixed and not schedule.blocks
                      and len(order) == len(goals.items) and set(order) == set(goals.items))
        if order_only:
            ordered_goals = type(goals)(name=goals.name)
            for name in order:
                ordered_goals.add(goals.get(name))
            goals = ordered_goals
        intent = ExperimentIntent(name=f"repair-{schedule.name}", scenario=scenario, goals=goals,
                                  decisions=schedule.repaired_decisions, seed=scenario.seed,
                                  initial_schedule=None if predicted_order else schedule_approximation(schedule),
                                  blocks=[b.clone() for b in schedule.blocks])
        from copy import copy
        repair_solver = copy(self)
        repair_solver._repairing = True
        result = repair_solver.plan(intent, window=window, revalidate_block_configuration=revalidate_block_configuration,
                           _model_order=order if order_only else ())
        if order_only and result.status != 'FEASIBLE':
            result = repair_solver.plan(intent, window=window, revalidate_block_configuration=revalidate_block_configuration)
        result.parent_ref = schedule.name
        from planner.domain.plans import schedule_hash
        result.diagnostics['repair_receipt'] = {'operation': 'repair',
            'input_schedule_hash': schedule_hash(schedule), 'result_schedule_hash': schedule_hash(result)}
        return result
