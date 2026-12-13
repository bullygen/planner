"""Один GDS для общего расписания с проверкой кандидатов выбранными L3.

Независимые наблюдения допускают наложение. Переходы и слежение проверяются
исполнителями на полной истории, а не подменяются нулевым временем наведения.
"""

import math
from contextlib import nullcontext
from copy import copy
from dataclasses import dataclass
from functools import cache
from typing import ClassVar

import gds

from planner.runtime.engines.implementation import engine_spec
from planner.domain import Action, ScheduleCandidate, Violation
from planner.domain.formula_constraints import snapshot_formulas
from planner.domain.plans import intent_from_schedule
from planner.domain.precedence import snapshot_precedences
from planner.domain.preferences import soft_preferences
from planner.errors import PlannerError
from planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO, validate_system_goals
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.constraints.formulas import install_formula_constraints, install_precedence
from planner.plugins.scheduler.optimization.statistics import ProblemAudit, count_gds, measured_search
from planner.plugins.scheduler.constraints.preferences import install_preferences
from planner.ports.runtime_budget import check_budget


@dataclass(frozen=True)
class PointingFailure:
    """An L3 turn depends on the earlier activities of its spacecraft, including live downlinks."""

    goal: int
    participants: frozenset
    prefix: tuple
    earliest: float | None
    quantum: float

    @staticmethod
    def preceding(placements, participants, goal):
        start = next((p.start for p in placements if p.action == goal and not p.omitted), None)
        if start is None:
            return None, ()
        events = tuple(sorted((p.action, p.start) for p in placements if not p.omitted and
                              p.action in participants and p.action != goal and p.start <= start))
        return start, events

    @classmethod
    def from_report(cls, error, placements, model_goals, indices, quantum):
        if (error.severity != 'hard' or len(error.activity_ids) != 1
                or error.code not in ('1417_SYSTEM_POINTING_GAP', '1418_SYSTEM_POINTING_UNCONFIRMED')):
            return None
        inputs = [key[6:] for key in error.causal_tags if key.startswith('model:')]
        if len(inputs) != 1 or inputs[0] not in model_goals or error.activity_ids[0] not in indices:
            return None
        goal = indices[error.activity_ids[0]]
        participants = frozenset(model_goals[inputs[0]])
        start, prefix = cls.preceding(placements, participants, goal)
        if start is None or goal not in participants:
            return None
        earliest = None
        if error.code == '1417_SYSTEM_POINTING_GAP':
            earliest = (error.observed or {}).get('earliest_start_s')
            if type(earliest) not in (int, float) or not math.isfinite(earliest):
                return None
        return cls(goal, participants, prefix, earliest, quantum)

    def conflict(self, placements):
        start, prefix = self.preceding(placements, self.participants, self.goal)
        if start is None or prefix != self.prefix or self.earliest is not None and start*self.quantum + 1e-8 >= self.earliest:
            return None
        reason = gds.Violation()
        reason.kind = '1417_SYSTEM_POINTING_GAP' if self.earliest is not None else '1418_SYSTEM_POINTING_UNCONFIRMED'
        reason.message = 'Начальное состояние и предшествующие действия совпадают с проверенной программой аппарата'
        reason.actions = [i for i,_ in prefix] + [self.goal]
        reason.begin = reason.end = -1
        reason.magnitude = 1. if self.earliest is None else self.earliest-start*self.quantum
        return reason


@dataclass(frozen=True)
class StationFailure:
    """Keep the entire measured program except the clocks of independent terminal radio contacts."""

    contacts: frozenset
    boundary_s: float
    quantum_s: float

    def signature(self, placements):
        entries = []
        for placement in placements:
            late_contact = placement.action in self.contacts and placement.start * self.quantum_s >= self.boundary_s
            entries.append((placement.action, placement.omitted, None if late_contact else placement.start))
        return tuple(sorted(entries))


class SystemScheduler:
    """Общий поиск времён с ресурсами участников и независимой физической проверкой."""

    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_PACKAGES = ("asc-gds",)
    IMPLEMENTATION_FILES: ClassVar = {
        "checker": "../checker.py",
        "search_view": "search_view.py",
        "contact_settling": "../../experiment/antenna/system_transfers.py",
        "formulas": "../../../domain/formula_constraints.py",
        "expressions": "../../../domain/rules/expressions.py",
        'goal_references': '../../../domain/rules/goal_references.py',
        "precedence_contract": "../../../domain/precedence.py",
        "preference_contract": "../../../domain/preferences.py",
        "native_formulas": "../constraints/formulas.py",
        "native_preferences": "../constraints/preferences.py",
        "observation_conditions": "../../../domain/rules/observation_conditions.py",
        "spacecraft_predicates": '../spacecraft/program/predicates.py',
        "system_twin": "../../twin/system.py",
        "projection": "../../experiment/system_runtime.py",
        "transfers": "../../experiment/data_transport/system_transfers.py",
        "delivery_receipt": "../../science/spacecraft/spacecraft_delivery.py",
        "fragment_coverage": "../../../physics/data_transport/coverage.py",
    }

    def __init__(self):
        self.twin = None
        self.spec = engine_spec(
            type(self),
            "scheduler",
            "system_gds",
            physical_checks=True,
            solver_methods=["solve_gds", "greedy", "min_conflicts"],
            hard_formula_constraints=True,
            soft_constraints=["formula", "suitability", "precedence"],
            local_window=False,
            local_quantum=False,
            block_configuration_revalidation=False,
        )

    def with_solver_method(self, method):
        if method not in self.spec.capabilities['solver_methods']:
            raise PlannerError('GDS_METHOD_UNAVAILABLE', 'Метод должен возвращать одно расписание')
        bound = copy(self)
        bound.solver_method = method
        return bound

    def with_twin(self, twin):
        result = copy(self)
        result.twin = twin
        return result

    @staticmethod
    def method_for(goals, preferences, objectives):
        """A fixed sum of mandatory exposures has the same value for every feasible schedule."""
        if preferences or any(goal.optional for goal in goals):
            return 'solve_gds'
        if any((item.get('source'), item.get('metric')) != ('planning', 'scheduled_time_s') for item in objectives):
            return 'solve_gds'
        return 'greedy'

    def check(self, schedule, *, twin=None, revalidate_block_configuration=False):
        selected = twin or self.twin
        if selected is None:
            raise PlannerError("TWIN_REQUIRED", "Общее расписание требует выбранного исполнителя")
        return check_schedule(
            schedule,
            dynamics=True,
            twin=selected,
            revalidate_block_configuration=revalidate_block_configuration,
        )

    def repair(self, schedule, feedback):
        if any(action.locked for action in schedule.actions) or schedule.scenario.config.get(
            "past_until_s", 0
        ):
            raise PlannerError(
                "SYSTEM_REPAIR_UNSUPPORTED",
                "Для закреплённого прошлого требуется согласованный ремонт общего состава",
            )
        solver = copy(self)
        solver._repairing = True
        return solver.plan(intent_from_schedule(schedule, name="repair-" + schedule.name))

    @measured_search
    def plan(self, intent):
        if self.twin is None:
            raise PlannerError("TWIN_REQUIRED", "Нужен общий исполнитель физических моделей")
        scene, goals = intent.scenario, intent.goals.get_items()
        validate_system_goals(scene, intent.goals)
        formulas = snapshot_formulas(scene, goals)
        precedences = snapshot_precedences(scene, goals)
        preferences = soft_preferences(scene, goals)
        quantum = scene.time_quantum_s
        settings = scene.config.get("system_planning", {})
        allowed = {"max_checks", "max_grid_cells", "iterations", "restarts", "repair_steps"}
        if (
            not isinstance(settings, dict)
            or set(settings) - allowed
            or any(type(value) is not int or value < 1 for value in settings.values())
        ):
            raise PlannerError(
                "SYSTEM_SEARCH_SETTINGS",
                "Настройки поиска требуют положительных целых значений известных параметров",
            )
        max_checks = settings.get("max_checks", 100)
        max_cells = settings.get("max_grid_cells", 200000)
        horizon = math.floor(scene.horizon_s / quantum)
        if horizon * len(goals) > max_cells:
            raise PlannerError("COMPUTE_BUDGET_EXHAUSTED", "Общая сетка превышает бюджет")
        # A receipt for an entire product cannot precede the end of its exposure.
        deadlines = {}
        contact_starts = {}
        for name, link in scene.config.get('system_transfers', {}).items():
            request = link['request']
            # The authored contract also checks a manually fixed contact starts strictly before this deadline.
            contact_starts[name] = (math.ceil(request['deadline_s'] / quantum) - 1) * quantum
            for name in request['observation_ids']:
                deadlines[name] = min(deadlines.get(name, scene.horizon_s), request['deadline_s'])
        from planner.plugins.scheduler.constraints.formulas import precedence_bounds
        preparation = getattr(self.twin, 'preparation_limits', None)
        if preparation:
            starts, station_groups = preparation(scene, precedences)
        else:
            readiness = getattr(self.twin, 'earliest_observations', None)
            starts, station_groups = readiness(scene, precedences) if readiness else {}, None
        bounds = precedence_bounds(goals, precedences, scene.horizon_s, earliest=starts, deadlines=deadlines)
        windows_by_goal = {}
        for goal in goals:
            length = gds.duration_slots(goal.duration_s, quantum)
            windows = []
            low, high = bounds.get(goal.name, (starts.get(goal.name, 0.), deadlines.get(goal.name, scene.horizon_s) - goal.duration_s))
            if goal.name in contact_starts:
                high = min(high, contact_starts[goal.name])
            intervals = [(w.start_s, w.end_s - goal.duration_s) for w in goal.windows] or [(0., scene.horizon_s - goal.duration_s)]
            for begin, end in intervals:
                first, last = math.ceil(max(low, begin) / quantum), math.floor(min(high, end) / quantum)
                if first <= last:
                    windows.append(gds.Window(first, min(horizon, last + length)))
            if not windows and not goal.optional:
                return ScheduleCandidate(
                    name="no-system-window",
                    scenario=scene.clone(),
                    goals=intent.goals.clone(),
                    status="INFEASIBLE",
                    violations=[
                        Violation(
                            name="window",
                            code="1472_SYSTEM_WINDOW_EMPTY",
                            message="Обязательное наблюдение не имеет допустимого начала на общей сетке",
                        )
                    ],
                )
            if windows:
                windows_by_goal[goal.name] = windows
        goals = [goal for goal in goals if goal.name in windows_by_goal]
        if not goals:
            return self.check(
                ScheduleCandidate(
                    name="empty-optional-program",
                    scenario=scene.clone(),
                    goals=intent.goals.clone(),
                    actions=[],
                )
            )
        problem = gds.Problem(horizon, quantum)
        base = gds.Resource()
        base.name = "Общие действия"
        base.capacity = max(1, len(goals))
        base.sequence = False
        problem.add_resource(base)
        resources = {}
        for name in sorted({resource for goal in goals for resource in goal.resources}):
            resource = gds.Resource()
            resource.name = name
            resource.capacity = 1.0
            resource.sequence = False
            resources[name] = problem.add_resource(resource)
        for goal in goals:
            action = gds.Action()
            action.name = goal.name
            action.optional = goal.optional
            action.priority = goal.priority
            mode = gds.Mode()
            mode.resource = 0
            mode.duration = goal.duration_s
            mode.demands = [gds.Demand(resources[name], 1.0) for name in goal.resources]
            action.modes = [mode]
            action.windows = windows_by_goal[goal.name]
            problem.add_action(action)
        install_formula_constraints(problem, formulas, goals, origin_s=0.0, quantum_s=quantum)
        from planner.plugins.scheduler.constraints.preferences import SuitabilityTrace
        trace = SuitabilityTrace(problem.horizon, 0.0, quantum)
        install_preferences(problem, preferences, goals, origin_s=0.0, quantum_s=quantum, trace=trace)
        indices = {goal.name: index for index, goal in enumerate(goals)}
        from planner.plugins.experiment.antenna.system_transfers import install_contact_settling
        install_contact_settling(problem, scene, indices, station_groups)
        for rule in precedences:
            expression = rule["expression"]
            before, after = expression["before"], expression["after"]
            if after not in indices:
                continue
            if before not in indices:
                # Предшественник без точки сетки может только отсутствовать.
                # Native callback не вызывается для omitted: optional after
                # можно пропустить, обязательный after даёт пустую область.
                problem.add_placement_suitability(indices[after], lambda _: 0.0)
            else:
                install_precedence(problem, expression, goals, indices, origin_s=0.0, quantum_s=quantum)
        model_goals = {name:{indices[goal] for field in ('observation_goals','transfer_goals','support_goals')
                        for goal in record.get(field, {}) if goal in indices}
                       for name,record in scene.config.get('system_programs', {}).items()}
        failed_prefixes = {}
        station_failures = {}
        checks, hits, checked_assignments = 0, 0, {}
        last_feedback = []
        best = None

        @cache
        def terminal_contacts(receiver):
            eligible = getattr(self.twin, 'terminal_radio_contacts', None)
            names = eligible(scene, receiver) if eligible else ()
            return frozenset(indices[g] for g in names if g in indices)

        def candidate(placements):
            actions = []
            for place in placements:
                if place.omitted:
                    continue
                goal = goals[place.action]
                actions.append(
                    Action(
                        name=goal.name,
                        goal_id=goal.name,
                        kind=goal.kind,
                        target_id=goal.target_id,
                        start_s=place.start * quantum,
                        duration_s=goal.duration_s,
                        resources=list(goal.resources),
                        parameters=goal.parameters,
                    )
                )
            return ScheduleCandidate(
                name="system-candidate", scenario=scene.clone(), goals=intent.goals.clone(), actions=actions
            )

        def validate(placements):
            nonlocal checks, hits, best, last_feedback
            check_budget()
            count_gds(schedule_validator_calls=1)
            present = {p.action for p in placements if not p.omitted}
            if any(not goal.optional and index not in present for index, goal in enumerate(goals)):
                return []
            key = tuple(sorted((p.action, p.start, p.omitted) for p in placements))
            if key in checked_assignments:
                hits += 1
                return checked_assignments[key]
            for scope, previous in station_failures.items():
                reason = previous.get(scope.signature(placements))
                if reason is not None:
                    hits += 1
                    return [reason]
            for failure in failed_prefixes:
                reason = failure.conflict(placements)
                if reason is not None:
                    hits += 1
                    return [reason]
            if checks >= max_checks:
                raise PlannerError("SYSTEM_SEARCH_LIMIT", "Исчерпан бюджет физических проверок общего плана")
            trial = candidate(placements)
            structural = check_schedule(trial, dynamics=False)
            if structural.status == "FEASIBLE":
                checks += 1
                report = self.twin.recheck_full_plan(structural, seed=intent.seed)
                errors = report.feedback.violations
                # Известный hard-отказ уже исключает этот вариант. Неизвестный
                # зависимый этап не должен останавливать поиск другого срока.
                if (
                    any(error.severity == "unknown" for error in errors)
                    and not any(error.severity == "hard" for error in errors)
                ) or (not report.success and not errors):
                    raise PlannerError(
                        "SYSTEM_MODEL_UNCONFIRMED",
                        "Исполнитель не подтвердил физический исход",
                        violations=[error.to_dict() for error in errors],
                    )
                if report.success:
                    best = trial
            else:
                errors = structural.violations
            last_feedback = [error.to_dict() for error in errors]
            result = []
            # Unknown downstream receipts cannot repair an already identified physical failure.
            hard = [error for error in errors if error.severity == 'hard']
            for error in hard or errors:
                failure = PointingFailure.from_report(error, placements, model_goals, indices, quantum)
                if failure is not None:
                    failed_prefixes[failure] = None
                    result.append(failure.conflict(placements))
                    continue
                item = gds.Violation()
                item.kind = error.code
                item.message = error.message
                item.magnitude = 1.0
                item.actions = [indices[name] for name in error.activity_ids if name in indices] or list(
                    range(len(goals))
                )
                item.begin = item.end = -1
                result.append(item)
                if error.code == '1213_SLEW_TOO_LONG' and error.severity == 'hard' and len(error.time_range) == 2:
                    models = [tag[6:] for tag in error.causal_tags if tag.startswith('model:')]
                    contacts = terminal_contacts(models[0]) if len(models) == 1 else frozenset()
                    if contacts:
                        other_ends = (p.start * quantum + goals[p.action].duration_s
                                      for p in placements if not p.omitted and p.action not in contacts)
                        scope = StationFailure(contacts, max(error.time_range[1], max(other_ends, default=0.)), quantum)
                        station_failures.setdefault(scope, {})[scope.signature(placements)] = item
            checked_assignments[key] = result
            return result

        problem.set_schedule_validator(validate, self.spec.implementation_digest)
        options = gds.SolverOptions()
        options.detailed_traces = False
        options.seed = intent.seed
        options.iterations = settings.get("iterations", 100)
        options.restarts = settings.get("restarts", 1)
        options.repair_steps = settings.get("repair_steps", 20)
        audit = ProblemAudit()
        stopped = False
        solved = None
        method = getattr(self, 'solver_method', None) or self.method_for(
            goals, preferences, scene.config.get('objectives', []))
        try:
            # Final certification below must run independently of all candidate checks.
            with getattr(self.twin, 'candidate_checks', nullcontext)():
                compiled = audit.compile(problem)
                if method == 'min_conflicts':
                    initial = []
                    if getattr(self, '_repairing', False) and intent.initial_schedule:
                        from planner.plugins.scheduler.optimization.search_view import assignment_for_schedule
                        initial = assignment_for_schedule(compiled, goals, intent.initial_schedule, quantum)
                    solved = audit.solve(method, gds.min_conflicts, compiled, initial, options)
                elif method == 'greedy':
                    solved = audit.solve(method, gds.greedy, compiled, options)
                else:
                    solved = audit.solve(method, gds.solve_gds, compiled, options)
            chosen = candidate(solved.placements)
            if not solved.feasible and best is not None:
                chosen = best
        except gds.EmptyDomainError as error:
            return ScheduleCandidate(
                name="empty-system-domain",
                scenario=scene.clone(),
                goals=intent.goals.clone(),
                status="INFEASIBLE",
                violations=[Violation(name="domain", code="0469_GDS_DOMAIN_EMPTY", message=str(error))],
            )
        except PlannerError as error:
            if error.code != "1453_SYSTEM_SEARCH_LIMIT":
                raise
            stopped = True
            chosen = best
        from planner.plugins.scheduler.optimization.search_view import search_view
        if chosen is None or (best is None and (stopped or not solved.feasible)):
            return ScheduleCandidate(
                name="system-search-limit",
                scenario=scene.clone(),
                goals=intent.goals.clone(),
                status="TIMEOUT",
                violations=[
                    Violation(
                        name="search-limit",
                        code="1453_SYSTEM_SEARCH_LIMIT",
                        message="В пределах поиска подтверждённое общее расписание не найдено",
                        severity="unknown",
                    )
                ],
                diagnostics={
                    "gds_search_view": search_view(problem, compiled, goals, solved, [method], 0.),
                    "placement_source": "no_accepted_plan",
                    "physical_checks": checks,
                    "cache_hits": hits,
                    "stop_reason": "physical_check_budget" if stopped else "gds_finished_without_feasible",
                    "last_candidate_violations": last_feedback,
                },
            )
        solution = solved if solved is not None and solved.feasible else None
        result = self.check(chosen)
        result.diagnostics.update(
            gds_search_view=search_view(problem, compiled, goals, solution, [method], 0., accepted=chosen),
            placement_source="solver_assignment" if solution is not None else "physically_validated_gds_candidate",
            solver_calls=[method], engine=self.spec.to_dict(), gds_suitability=trace.report(),
            physical_checks=checks,
            cache_hits=hits,
            stop_reason="physical_check_budget" if stopped else "gds_finished",
        )
        return result
