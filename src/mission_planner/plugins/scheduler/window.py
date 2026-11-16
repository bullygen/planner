"""Общий локальный горизонт L2 для antennaarray/spacecraft/svlbi.

Окно ограничивает только переменные GDS. Исходная эпоха, состояние и журнал
действий не обрезаются; physics callbacks получают полный предшествующий план.
"""

import math
from dataclasses import dataclass

from mission_planner.domain import Goals, ScheduleCandidate
from mission_planner.errors import PlannerError


@dataclass
class PlanningWindow:
    """Внутренний контекст поиска; не самостоятельный сертификат исполнения."""

    start_s: float
    end_s: float
    selected: set[str]
    preserved: list
    source: ScheduleCandidate
    quantum_s: float

    @classmethod
    def prepare(cls, schedule, start_s, end_s, goal_ids=None, *, quantum_s=None):
        """Защитить действия вне окна и весь зафиксированный/past payload."""
        base_quantum = schedule.scenario.time_quantum_s
        quantum = base_quantum if quantum_s is None else quantum_s
        if (not math.isfinite(quantum) or quantum < base_quantum
                or abs(quantum / base_quantum - round(quantum / base_quantum)) > 1e-8):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Локальный шаг должен быть положительным кратным базового шага")
        if (not all(math.isfinite(x) for x in (start_s, end_s)) or not 0 <= start_s < end_s <= schedule.scenario.horizon_s
                or any(abs(x / quantum - round(x / quantum)) > 1e-8 for x in (start_s, end_s))):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Границы окна должны лежать на сетке внутри горизонта")
        if start_s < schedule.scenario.config.get("past_until_s", 0):
            raise PlannerError("LOCKED_PLAN", "Окно поиска начинается в зафиксированном прошлом")
        crossing = [a.name for a in schedule.actions if a.start_s < start_s < a.get_end_s() or a.start_s < end_s < a.get_end_s()]
        if crossing:
            raise PlannerError("PLANNING_WINDOW_CUTS_ACTION", "Расширьте окно до границ пересекающих его действий", actions=crossing)
        all_goals = {g.name for g in schedule.goals.get_items()}
        selected = (set(goal_ids) if goal_ids is not None else
                    {a.goal_id for a in schedule.actions if start_s <= a.start_s < end_s and not a.locked
                     and not a.parameters.get("generated_transition")})
        if not selected or selected - all_goals or (goal_ids is not None and len(selected) != len(goal_ids)):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Выберите уникальные существующие цели для поиска в окне")
        for action in schedule.actions:
            if action.goal_id in selected and (action.locked or not start_s <= action.start_s < end_s):
                raise PlannerError("LOCKED_PLAN", "Выбрано зафиксированное действие или действие за пределами окна", action=action.name)
        if any(schedule.goals.get(g).parameters.get("generated_transition") for g in selected):
            raise PlannerError("PLANNING_WINDOW_INVALID", "Выберите научную/служебную цель; её свободный автопереход пересчитается вместе с ней")
        preserved = []
        for action in schedule.actions:
            if action.goal_id in selected:
                continue
            if (action.parameters.get("generated_transition") and action.parameters.get("transition_to") in selected
                    and not action.locked):
                if action.start_s < start_s:
                    raise PlannerError("PLANNING_WINDOW_CUTS_TRANSITION", "Включите предшествующее перенаведение в окно поиска")
                continue
            preserved.append(action.clone())
        for action in preserved:
            if start_s <= action.start_s < end_s and abs((action.start_s - start_s) / quantum - round((action.start_s - start_s) / quantum)) > 1e-8:
                raise PlannerError("PLANNING_WINDOW_INVALID", "Фиксированное действие внутри окна не лежит на выбранной сетке")
        return cls(float(start_s), float(end_s), selected, preserved, schedule.clone(), float(quantum))

    def local_goals(self):
        """Выбранные цели и неподвижные действия внутри окна как hard domains GDS."""
        return self.selected | {a.goal_id for a in self.preserved if self.start_s <= a.start_s < self.end_s}

    def prefix(self):
        """Полный причинный prefix в исходных координатах времени, до начала окна."""
        actions = [a.clone() for a in self.preserved if a.get_end_s() <= self.start_s]
        goals = Goals(name="window-prefix-goals")
        for action in actions:
            goals.add(self.source.goals.get(action.goal_id).clone())
        scenario = self.source.scenario.clone()
        scenario.horizon_s = max(scenario.time_quantum_s, self.start_s)
        if scenario.config.get('constraints'):
            from mission_planner.domain.preferences import soft_preferences
            from mission_planner.domain.formula_constraints import snapshot_formulas, project_snapshot_constraints
            from mission_planner.domain.precedence import snapshot_precedences
            # Сначала подтвердить IDs/контракт полного источника: ошибочное
            # правило нельзя спрятать удалением будущих целей из prefix.
            soft_preferences(self.source.scenario, self.source.goals.get_items(), self.source.blocks)
            snapshot_formulas(self.source.scenario, self.source.goals.get_items())
            snapshot_precedences(self.source.scenario, self.source.goals.get_items())
            present = {action.goal_id for action in actions}
            if scenario.scenario == 'spacecraft':
                from mission_planner.plugins.scheduler.spacecraft.spacecraft_predicates import retain_predicate_context
                retain_predicate_context(scenario, self.source.goals.get_items())
            scenario.config['constraints'] = project_snapshot_constraints(scenario.config['constraints'], present)
        names = {a.name for a in actions}
        scenario.config["locked_actions"] = [a for a in scenario.config.get("locked_actions", []) if a["name"] in names]
        blocks = [b.clone() for b in self.source.blocks if set(b.action_map.values()) <= names]
        return ScheduleCandidate(name="window-prefix", scenario=scenario, goals=goals, actions=actions, blocks=blocks)

    def boundary_limits(self, goal_id):
        """Предшествование через границу окна превращается в точные временные границы."""
        lower, upper = self.start_s, self.end_s
        local_ids = self.local_goals()
        outside = {a.goal_id: a for a in self.preserved if a.goal_id not in local_ids}
        constraints = list(self.source.scenario.config.get("constraints", []))
        from mission_planner.domain.precedence import block_precedences
        constraints.extend(block_precedences(self.source.scenario, self.source.blocks))
        if self.source.scenario.scenario == "spacecraft":
            from mission_planner.plugins.scheduler.spacecraft.spacecraft_calibration import calibration_constraints
            constraints.extend(calibration_constraints(self.source.goals))
        for constraint in constraints:
            rule = constraint.get("expression", {})
            if constraint.get("kind") == "soft" or rule.get("kind") != "precedence":
                continue
            before, after, gap = rule["before"], rule["after"], rule.get("min_gap_s", 0.)
            if after == goal_id and before not in local_ids:
                lower = max(lower, outside[before].get_end_s() + gap) if before in outside else math.inf
                if before in outside and "max_gap_s" in rule:
                    upper = min(upper, outside[before].get_end_s() + rule["max_gap_s"] + self.source.goals.get(goal_id).duration_s)
            if before == goal_id and after in outside:
                upper = min(upper, outside[after].start_s - gap)
                if "max_gap_s" in rule:
                    lower = max(lower, outside[after].start_s - rule["max_gap_s"] - self.source.goals.get(goal_id).duration_s)
        return lower, upper
