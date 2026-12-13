"""L2: локальные GDS окна с неизменной эпохой и полным пересчётом выбранного L3."""

from planner.runtime.engines.implementation import engine_spec
from planner.domain import BlockContract, PlanNode
from planner.domain.hierarchy import configuration_hash, node_hash, validate_node
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.outer.windows import allocate_windows
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.mission import refine_next_window
from planner.plugins.scheduler.spacecraft.dynamics.controls import control_target


def session_hierarchy(schedule, windows):
    """Зафиксировать фактические действия: сеанс, окно, действие и его физическая подготовка."""
    require_checked(schedule)
    root = PlanNode(name="windowed-plan", level="session", mode="FROZEN", goals=schedule.goals.clone(),
        contract=BlockContract(name="session-contract", duration={"nominal": schedule.scenario.horizon_s},
            validated_config_hashes=[configuration_hash(schedule.scenario)]))
    captured = set()
    for window in windows:
        actions = [a for a in schedule.actions if window["start_s"] <= a.start_s < a.get_end_s() <= window["end_s"]]
        if not actions:
            continue
        node = PlanNode(name="window-" + window["window_id"], level="block", mode="FROZEN", offset_s=window["start_s"])
        groups = {}
        for action in actions:
            groups.setdefault(control_target(action) or action.goal_id, []).append(action)
        for key, members in groups.items():
            origin = min(a.start_s for a in members)
            batch = PlanNode(name=node.name + ":" + key, level="routine", mode="FROZEN", offset_s=origin - window["start_s"])
            for action in members:
                local = action.clone()
                local.start_s -= origin
                local.locked = True
                batch.actions.append(local)
                captured.add(action.name)
            batch.provenance["content_hash"] = node_hash(batch)
            node.children.append(batch)
        node.provenance["content_hash"] = node_hash(node)
        root.children.append(node)
    if captured != {a.name for a in schedule.actions}:
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Действия вне назначенных окон нельзя включить в сеанс")
    root.provenance = {"schedule_hash": schedule.checked_hash, "content_hash": node_hash(root)}
    validate_node(root)
    return root


class WindowScheduler:
    """Одни временные окна для всех доменов GDS; L3 выбирает профиль пользователя."""

    SCENARIOS = GdsScheduler.SCENARIOS
    PLUGIN_ID = "windowed_gds"
    derived_goals = staticmethod(GdsScheduler.derived_goals)

    def __init__(self, spacecraft_twin=None):
        self.local = GdsScheduler(spacecraft_twin=spacecraft_twin)
        self.spec = engine_spec(type(self), "scheduler", self.PLUGIN_ID, repair=True,
            local_window=True, local_quantum=True, block_configuration_revalidation=True,
            physical_checks=True, external_durations=True, hierarchical_session=True, global_repair=False)

    @property
    def twin(self):
        return self.local.spacecraft_twin

    def with_twin(self, twin):
        """Окна и полный физический пересчёт используют выбранный L3."""
        from copy import copy
        bound = copy(self)
        bound.local = self.local.with_twin(twin)
        return bound

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Проверить результат выбранным локальным L2 и переданным L3."""
        return self.local.check(schedule, twin=twin, dynamics=dynamics,
            revalidate_block_configuration=revalidate_block_configuration)

    def plan(self, intent):
        """Выполнить все окна. Ни один успешный короткий prefix не завершает сеанс."""
        allocation = allocate_windows(intent, intent.scenario.config.get("session_windows"))
        result, status = self._refine_windows(intent, allocation, 'session_windows',
            'full-prefix-replay; original epoch and initial state')
        if status == "REFINED" and result.actions:
            result.diagnostics["session_hierarchy"] = session_hierarchy(result, allocation.windows).to_dict()
        return result

    def _refine_windows(self, intent, allocation, field, state_mode):
        from planner.plugins.twin import checking_twin
        # Only the bound scheduler knows the validated windows, including automatic antenna windows.
        self.planning_windows = allocation.windows
        selected = self.local.twin_for(intent.scenario)
        progress = None
        with checking_twin(intent.scenario, selected) as twin:
            local = self.local if twin is selected else self.local.with_twin(twin)
            while progress is None or progress.status == "PARTIAL":
                progress = refine_next_window(allocation, local, twin, progress=progress)
        result = progress.schedule if progress.status == "REFINED" else progress.last_attempt
        result.diagnostics[field] = {"status": progress.status, "history": progress.history,
            "full_horizon_s": intent.scenario.horizon_s, "validated_until_s": progress.provenance["validated_until_s"],
            "allocation_hash": allocation.summary["allocation_hash"],
            "max_gds_grid_cells": max(h["gds_grid_cells"] for h in progress.history),
            "state_mode": state_mode}
        return result, progress.status

    def repair(self, schedule, feedback, *, window_s=None, goal_ids=None, revalidate_block_configuration=False, quantum_s=None):
        """Локальная правка требует явного окна; frozen/past payload сохраняется GDS."""
        if window_s is None:
            raise PlannerError("REPAIR_WINDOW_REQUIRED", "Выберите окно и действия для локального исправления")
        result = self.local.repair(schedule, feedback, window_s=window_s, goal_ids=goal_ids,
            revalidate_block_configuration=revalidate_block_configuration, quantum_s=quantum_s)
        if result.status == "FEASIBLE" and result.actions:
            result.diagnostics["session_hierarchy"] = session_hierarchy(result, result.scenario.config["session_windows"]).to_dict()
        return result
