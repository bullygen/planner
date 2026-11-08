"""Совместный допуск одного расписания по реальным моделям его исполнителей.

Физические уравнения принадлежат выбранным L3. Здесь нет независимого поиска
локальных планов и нет суммирования независимых научных оценок.
"""

from copy import deepcopy
from typing import ClassVar

from mission_planner.app.registry import engine_spec
from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation
from mission_planner.domain.dynamics import checked_twin_result
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.plugins.experiment.system_runtime import (
    SYSTEM_SCENARIO,
    model_programs,
    project_schedule,
    validate_system_goals,
)
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.ports.execution_measurements import measured_engine_adapter
from mission_planner.ports.runtime_budget import check_budget


class SystemTwin:
    """Одна программа, отдельные состояния объектов и общий признак выполненного наблюдения."""

    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_FILES: ClassVar = {"projection": "../experiment/system_runtime.py"}

    def __init__(self, registry, planner=None):
        self.registry, self.planner = registry, planner
        self.spec = engine_spec(
            type(self),
            "twin",
            "system",
            description="Совместное исполнение общей программы",
            planning_prefix=False,
        )

    @measured_engine_adapter("l3_simulator_calls")
    def recheck_full_plan(self, schedule, seed=42):
        return self._run(schedule, seed=seed, keep=False)

    @measured_engine_adapter("l3_simulator_calls")
    def simulate_nominal(self, schedule, seed=42):
        require_checked(schedule)
        return self._run(schedule, seed=seed, keep=True)

    @measured_engine_adapter("l3_simulator_calls")
    def _simulate_component(self, local, *, seed, keep):
        """Считать каждый реальный вызов, в том числе внешней модели без измерителя."""
        if keep and self.planner is not None:
            return self.planner.simulate(local, seed=seed)
        twin = self.registry.resolve("twin", local.scenario)
        expected = schedule_hash(local)
        result = twin.simulate_nominal(local, seed=seed)
        return checked_twin_result(result, local, expected_hash=expected)

    def _run(self, schedule, *, seed, keep):
        validate_system_goals(schedule.scenario, schedule.goals)
        programs = model_programs(schedule.scenario)
        errors, states, completed, receipts, model_seeds = [], {}, {}, {}, {}
        required = {action.goal_id: [] for action in schedule.actions}
        for name, (native, mapping) in programs.items():
            check_budget()
            local, reverse = project_schedule(schedule, native, mapping)
            local = check_schedule(local, dynamics=False)
            for common in mapping:
                if common in required:
                    required[common].append((name, mapping[common][0]))
            if local.status != "FEASIBLE":
                result = None
                local_errors = local.violations
                completed[name] = set()
                states[name] = None
            else:
                model_seeds[name] = native.seed
                result = self._simulate_component(local, seed=native.seed, keep=keep)
                if keep and self.planner is not None:
                    receipts[name] = {"name": result.name, "schedule_hash": schedule_hash(local)}
                states[name] = deepcopy(result.final_state)
                planned = {action.goal_id: action for action in local.actions}
                completed[name] = {
                    action.goal_id for action in result.executed_actions
                    if action.goal_id in planned
                    and action.start_s == planned[action.goal_id].start_s
                    and action.duration_s == planned[action.goal_id].duration_s
                    and action.kind == planned[action.goal_id].kind
                    and action.target_id == planned[action.goal_id].target_id
                    and set(action.resources) == set(planned[action.goal_id].resources)
                    and len(action.resources) == len(planned[action.goal_id].resources)
                }
                local_errors = result.feedback.violations
                if not result.success and not local_errors:
                    local_errors = [
                        Violation(
                            name="unconfirmed",
                            code="SYSTEM_MODEL_UNCONFIRMED",
                            message="Исполнитель не подтвердил свою программу",
                            severity="unknown",
                        )
                    ]
            for error in local_errors:
                actions = sorted(
                    {reverse[identity] for identity in error.activity_ids if identity in reverse}
                )
                if not actions:
                    actions = sorted(mapping)
                errors.append(
                    Violation(
                        name=f"model-{len(errors)}",
                        code=error.code,
                        message=f"{name}: {error.message}",
                        activity_ids=actions,
                        time_range=list(error.time_range),
                        observed=deepcopy(error.observed),
                        limit=deepcopy(error.limit),
                        severity=error.severity,
                        causal_tags=[f"model:{name}", *error.causal_tags],
                    )
                )
        executed = [
            action.clone()
            for action in schedule.actions
            if required[action.goal_id]
            and all(goal in completed[name] for name, goal in required[action.goal_id])
        ]
        if len(executed) != len(schedule.actions) and not errors:
            errors.append(
                Violation(
                    name="incomplete",
                    code="SYSTEM_EXECUTION_INCOMPLETE",
                    message="Не все участники подтвердили общие действия",
                    severity="unknown",
                )
            )
        return TwinRunResult(
            name="system-execution",
            schedule=schedule.clone(),
            success=not errors,
            executed_actions=executed,
            final_state={"models": states},
            feedback=DynamicConstraintFeedback(name="system-feedback", violations=errors),
            provenance={
                "engine": self.spec.to_dict(),
                "seed": seed,
                "model_seeds": model_seeds,
                "model_results": receipts,
                "scope": "common schedule, component model execution",
            },
            fidelity="component_models",
            applicability=[
                "Начала и длительности общих наблюдений едины для всех участников",
                "Физические состояния рассчитывают выбранные модели; прямое взаимное воздействие моделей не добавлено",
                "Совместный научный L4 и передача данных этим координатором не рассчитываются",
            ],
        )
