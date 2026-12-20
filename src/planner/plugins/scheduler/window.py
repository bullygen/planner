"""Общий локальный горизонт L2 для antennaarray/spacecraft/svlbi.

Окно ограничивает только переменные GDS. Исходная эпоха, состояние и журнал
действий не обрезаются; physics callbacks получают полный предшествующий план.
"""

import math
from dataclasses import dataclass

from planner.domain import ExperimentIntent, Goals, ScheduleCandidate
from planner.errors import PlannerError
from planner.ports.schema import finite_number
from planner.plugins.scheduler.spacecraft.dynamics.controls import control_target, generated_control


def event_search(context, draft, receipt, options, *, name, trigger, needed, error_code, kinds):
    """Подготовить задачу L1 для переменных выбранного будущего окна после локального ремонта."""
    if options is None:
        receipt["pareto_status"] = "not_requested"
        return None
    requested = options.get("trigger", trigger)
    if requested not in ("always", trigger):
        raise PlannerError(error_code, f"trigger: always или {trigger}")
    if not receipt["goal_ids"] or requested != "always" and not needed:
        receipt["pareto_status"] = "not_needed"
        return None
    if context.planner.run_directory is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Pareto требует каталог durable run")
    variables = options.get("variables")
    if not isinstance(variables, list) or not variables:
        raise PlannerError(error_code, "Задайте непустой список variables для поиска после события")
    start, end = receipt["window_s"]
    for variable in variables:
        if (not isinstance(variable, dict) or variable.get("kind") not in kinds
                or variable.get("goal_id") not in receipt["goal_ids"]):
            raise PlannerError(error_code, "Укажите допустимую переменную выбранной будущей цели", kinds=kinds)
        bounds = variable.get("bounds")
        if (not isinstance(bounds, list) or len(bounds) != 2 or not all(map(finite_number, bounds))
                or bounds[0] >= bounds[1]):
            raise PlannerError(error_code, "Задайте конечные возрастающие bounds")
        if variable["kind"] == "preferred_start":
            duration = draft.goals.get(variable["goal_id"]).duration_s
            if bounds[0] < start or bounds[1] > end - duration:
                raise PlannerError(error_code, "Старты должны лежать в выбранном будущем окне")
    return ExperimentIntent(name=name, snapshot=draft.snapshot.clone(), goals=draft.goals.clone(),
                            blocks=[block.clone() for block in draft.blocks],
                            decisions=dict(draft.repaired_decisions), seed=draft.snapshot.seed)


def validate_prefix_rules(snapshot, goals, blocks=()):
    """Связать правила с полной программой до отсечения будущих целей."""
    if snapshot.config.get('constraints'):
        from planner.domain.preferences import soft_preferences
        from planner.domain.formula_constraints import snapshot_formulas
        from planner.domain.precedence import snapshot_precedences
        soft_preferences(snapshot, goals, blocks)
        snapshot_formulas(snapshot, goals)
        snapshot_precedences(snapshot, goals)


def prefix_snapshot(source, goals, actions, horizon_s):
    """Сохранить эпоху и применимые правила для материализованных действий."""
    snapshot = source.clone()
    snapshot.horizon_s = max(snapshot.time_quantum_s, horizon_s)
    config = snapshot.config
    if config.get('constraints'):
        from planner.domain.formula_constraints import project_snapshot_constraints
        if snapshot.domain == 'spacecraft':
            from planner.plugins.scheduler.spacecraft.program.predicates import retain_predicate_context
            retain_predicate_context(snapshot, goals)
        config['constraints'] = project_snapshot_constraints(config['constraints'], {a.goal_id for a in actions})
    names = {a.name for a in actions}
    config['locked_actions'] = [a for a in config.get('locked_actions', []) if a['name'] in names]
    return snapshot, names


@dataclass
class PlanningWindow:
    """Внутренний контекст поиска; не самостоятельный сертификат исполнения."""

    start_s: float
    end_s: float
    selected: set[str]
    preserved: list
    source: ScheduleCandidate
    quantum_s: float
    local: set[str]
    outside: list

    @classmethod
    def prepare(cls, schedule, start_s, end_s, goal_ids=None, *, quantum_s=None):
        """Защитить действия вне окна и весь зафиксированный/past payload."""
        return cls._prepare(schedule.clone(), start_s, end_s, goal_ids, quantum_s)

    @classmethod
    def _prepare(cls, schedule, start_s, end_s, goal_ids, quantum_s):
        base_quantum = schedule.snapshot.time_quantum_s
        quantum = base_quantum if quantum_s is None else quantum_s
        if (not math.isfinite(quantum) or quantum < base_quantum
                or abs(quantum / base_quantum - round(quantum / base_quantum)) > 1e-8):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Локальный шаг должен быть положительным кратным базового шага")
        if (not all(math.isfinite(x) for x in (start_s, end_s)) or not 0 <= start_s < end_s <= schedule.snapshot.horizon_s
                or any(abs(x / quantum - round(x / quantum)) > 1e-8 for x in (start_s, end_s))):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Границы окна должны лежать на сетке внутри горизонта")
        if start_s < schedule.snapshot.config.get("past_until_s", 0):
            raise PlannerError("LOCKED_PLAN", "Окно поиска начинается в зафиксированном прошлом")
        crossing = [a.name for a in schedule.actions if a.start_s < start_s < a.get_end_s() or a.start_s < end_s < a.get_end_s()]
        if crossing:
            raise PlannerError("PLANNING_WINDOW_CUTS_ACTION", "Расширьте окно до границ пересекающих его действий", actions=crossing)
        goals = schedule.goals.get_all()
        selected = (set(goal_ids) if goal_ids is not None else
                    {a.goal_id for a in schedule.actions if start_s <= a.start_s < end_s and not a.locked
                     and not generated_control(a)})
        if not selected or not selected.issubset(goals) or (goal_ids is not None and len(selected) != len(goal_ids)):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Выберите уникальные существующие цели для поиска в окне")
        for action in schedule.actions:
            if action.goal_id in selected and (action.locked or not start_s <= action.start_s < end_s):
                raise PlannerError("LOCKED_PLAN", "Выбрано зафиксированное действие или действие за пределами окна", action=action.name)
        if any(generated_control(goals[g]) for g in selected):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Выберите цель наблюдения или обслуживания. APS пересчитает перенаведение и удержание.")
        preserved, local = [], selected.copy()
        for action in schedule.actions:
            if action.goal_id in selected:
                continue
            if not action.locked and generated_control(action) and control_target(action) in selected:
                if action.start_s < start_s:
                    raise PlannerError("PLANNING_WINDOW_CUTS_TRANSITION", "Включите предшествующее перенаведение или удержание в окно поиска")
                continue
            preserved.append(action)
            if start_s <= action.start_s < end_s:
                slot = (action.start_s - start_s) / quantum
                if abs(slot - round(slot)) > 1e-8:
                    raise PlannerError("PLANNING_WINDOW_INVALID", "Фиксированное действие внутри окна не лежит на выбранной сетке")
                local.add(action.goal_id)
        outside = [a for a in preserved if a.goal_id not in local]
        return cls(float(start_s), float(end_s), selected, preserved, schedule, float(quantum), local, outside)

    def for_candidate(self, intent, *, added=(), removed=()):
        """Перепроверить окно после замены целей, сохранив время и сетку исходного плана."""
        source = self.source.clone()
        source.set({'snapshot': intent.snapshot.clone(), 'goals': intent.goals.clone()})
        if removed:
            source.actions = [a for a in source.actions if a.goal_id not in removed]
        selected = self.selected.difference(removed).union(added)
        return self._prepare(source, self.start_s, self.end_s, selected, self.quantum_s)

    def prefix(self):
        """Полный причинный prefix в исходных координатах времени, до начала окна."""
        actions = [a.clone() for a in self.preserved if a.get_end_s() <= self.start_s]
        goals = Goals(name="window-prefix-goals")
        for action in actions:
            goals.add(self.source.goals.get(action.goal_id))
        source_goals = self.source.goals.get_items()
        validate_prefix_rules(self.source.snapshot, source_goals, self.source.blocks)
        snapshot, names = prefix_snapshot(self.source.snapshot, source_goals, actions, self.start_s)
        blocks = [b.clone() for b in self.source.blocks if set(b.action_map.values()) <= names]
        return ScheduleCandidate(name="window-prefix", snapshot=snapshot, goals=goals, actions=actions, blocks=blocks)

    def boundary_limits_for(self, goal_ids):
        """Apply each crossing constraint once, using the original goal durations."""
        limits = {name: (self.start_s, self.end_s) for name in goal_ids}
        if not limits:
            return limits
        local_ids = self.local
        outside = {a.goal_id: a for a in self.outside}
        constraints = list(self.source.snapshot.config.get("constraints", []))
        from planner.domain.precedence import block_precedences
        constraints.extend(block_precedences(self.source.snapshot, self.source.blocks))
        if self.source.snapshot.domain == "spacecraft":
            from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_constraints
            constraints.extend(calibration_constraints(self.source.goals))
        for constraint in constraints:
            rule = constraint.get("expression", {})
            if constraint.get("kind") == "soft" or rule.get("kind") != "precedence":
                continue
            before, after, gap = rule["before"], rule["after"], rule.get("min_gap_s", 0.)
            if after in limits and before not in local_ids:
                lower, upper = limits[after]
                lower = max(lower, outside[before].get_end_s() + gap) if before in outside else math.inf
                if before in outside and "max_gap_s" in rule:
                    upper = min(upper, outside[before].get_end_s() + rule["max_gap_s"] + self.source.goals.get(after).duration_s)
                limits[after] = lower, upper
            if before in limits and after in outside:
                lower, upper = limits[before]
                upper = min(upper, outside[after].start_s - gap)
                if "max_gap_s" in rule:
                    lower = max(lower, outside[after].start_s - rule["max_gap_s"] - self.source.goals.get(before).duration_s)
                limits[before] = lower, upper
        return limits
