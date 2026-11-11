"""Один GDS для общего расписания с проверкой кандидатов выбранными L3.

Независимые наблюдения допускают наложение. Переходы и слежение проверяются
исполнителями на полной истории, а не подменяются нулевым временем наведения.
"""

import math
from copy import copy
from typing import ClassVar

import gds

from mission_planner.app.registry import engine_spec
from mission_planner.domain import Action, ScheduleCandidate, Violation
from mission_planner.domain.plans import intent_from_schedule
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_runtime import SYSTEM_SCENARIO, validate_system_goals
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.statistics import ProblemAudit, count_gds, measured_search
from mission_planner.ports.runtime_budget import check_budget


class SystemScheduler:
    """Общий поиск времён с ресурсами участников и независимой физической проверкой."""

    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_PACKAGES = ("asc-gds",)
    IMPLEMENTATION_FILES: ClassVar = {
        "system_twin": "../../twin/system.py",
        "projection": "../../experiment/system_runtime.py",
        "transfers": "../../experiment/data_transport/system_transfers.py",
        'delivery_receipt': '../../science/spacecraft/spacecraft_delivery.py',
        'fragment_coverage': '../../../physics/data_transport/coverage.py',
    }

    def __init__(self):
        self.twin = None
        self.spec = engine_spec(
            type(self),
            "scheduler",
            "system_gds",
            physical_checks=True,
            local_window=False,
            local_quantum=False,
            block_configuration_revalidation=False,
        )

    def with_twin(self, twin):
        result = copy(self)
        result.twin = twin
        return result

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
        return self.plan(intent_from_schedule(schedule))

    @measured_search
    def plan(self, intent):
        if self.twin is None:
            raise PlannerError("TWIN_REQUIRED", "Нужен общий исполнитель физических моделей")
        scene, goals = intent.scenario, intent.goals.get_items()
        validate_system_goals(scene, intent.goals)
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
        if type(max_checks) is not int or max_checks < 1 or type(max_cells) is not int or max_cells < 1:
            raise PlannerError("SYSTEM_SEARCH_SETTINGS", "Нужны положительные целые пределы проверки и сетки")
        horizon = math.floor(scene.horizon_s / quantum)
        if horizon * len(goals) > max_cells:
            raise PlannerError("COMPUTE_BUDGET_EXHAUSTED", "Общая сетка превышает бюджет")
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
            length = gds.duration_slots(goal.duration_s, quantum)
            windows = []
            for window in goal.windows:
                first = math.ceil(window.start_s / quantum)
                last = math.floor((window.end_s - goal.duration_s) / quantum)
                if first <= last:
                    windows.append(gds.Window(first, last + length))
            if not windows:
                return ScheduleCandidate(
                    name="no-system-window",
                    scenario=scene.clone(),
                    goals=intent.goals.clone(),
                    status="INFEASIBLE",
                    violations=[
                        Violation(
                            name="window",
                            code="SYSTEM_WINDOW_EMPTY",
                            message="Наблюдение не имеет допустимого начала на общей сетке",
                        )
                    ],
                )
            action.windows = windows
            problem.add_action(action)
        checks, hits, cache = 0, 0, {}
        last_feedback = []
        best = None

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
            if len([p for p in placements if not p.omitted]) != len(goals):
                return []
            key = tuple(sorted((p.action, p.start, p.omitted) for p in placements))
            if key in cache:
                hits += 1
                return cache[key]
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
                if (any(error.severity == "unknown" for error in errors)
                        and not any(error.severity == "hard" for error in errors)) or (
                    not report.success and not errors
                ):
                    raise PlannerError(
                        "SYSTEM_MODEL_UNCONFIRMED", "Исполнитель не подтвердил физический исход",
                        violations=[error.to_dict() for error in errors],
                    )
                if report.success:
                    best = trial
            else:
                errors = structural.violations
            last_feedback = [error.to_dict() for error in errors]
            result = []
            indices = {goal.name: i for i, goal in enumerate(goals)}
            for error in errors:
                item = gds.Violation()
                item.kind = error.code
                item.message = error.message
                item.magnitude = 1.0
                item.actions = [indices[name] for name in error.activity_ids if name in indices] or list(
                    range(len(goals))
                )
                item.begin = item.end = -1
                result.append(item)
            cache[key] = result
            return result

        problem.set_schedule_validator(validate, self.spec.implementation_digest)
        options = gds.SolverOptions()
        options.seed = intent.seed
        options.iterations = settings.get("iterations", 100)
        options.restarts = settings.get("restarts", 1)
        options.repair_steps = settings.get("repair_steps", 20)
        audit = ProblemAudit()
        stopped = False
        try:
            compiled = audit.compile(problem)
            solved = audit.solve("solve_gds", gds.solve_gds, compiled, options)
            chosen = candidate(solved.placements)
            if not solved.feasible and best is not None:
                chosen = best
        except gds.EmptyDomainError as error:
            return ScheduleCandidate(
                name="empty-system-domain",
                scenario=scene.clone(),
                goals=intent.goals.clone(),
                status="INFEASIBLE",
                violations=[Violation(name="domain", code="GDS_DOMAIN_EMPTY", message=str(error))],
            )
        except PlannerError as error:
            if error.code != "SYSTEM_SEARCH_LIMIT":
                raise
            stopped = True
            chosen = best
        if chosen is None or (best is None and (stopped or not solved.feasible)):
            return ScheduleCandidate(
                name="system-search-limit",
                scenario=scene.clone(),
                goals=intent.goals.clone(),
                status="TIMEOUT",
                violations=[
                    Violation(
                        name="search-limit",
                        code="SYSTEM_SEARCH_LIMIT",
                        message="В пределах поиска подтверждённое общее расписание не найдено",
                        severity="unknown",
                    )
                ],
                diagnostics={
                    "physical_checks": checks,
                    "cache_hits": hits,
                    "stop_reason": "physical_check_budget" if stopped else "gds_finished_without_feasible",
                    "last_candidate_violations": last_feedback,
                },
            )
        result = self.check(chosen)
        result.diagnostics.update(
            physical_checks=checks,
            cache_hits=hits,
            stop_reason="physical_check_budget" if stopped else "gds_finished",
        )
        return result
