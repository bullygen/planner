"""L2 только КРСДБ: локальные GDS окна с неизменной эпохой и полным SOAP prefix.

Верхний сеанс не создаёт общую секундную матрицу GDS. Уже подтверждённые
окна фиксируются; ресурсы/маховики пересчитываются причинно от начала сеанса.
"""

from mission_planner.app.registry import engine_spec
from mission_planner.domain import BlockContract, PlanNode
from mission_planner.domain.hierarchy import configuration_hash, node_hash, validate_node
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.svlbi import allocate_session
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window


def session_hierarchy(schedule, windows):
    """Зафиксировать фактические действия: сеанс → окно → batch/служебный узел."""
    require_checked(schedule)
    root = PlanNode(name="svlbi-session-plan", level="session", mode="FROZEN", goals=schedule.goals.clone(),
        contract=BlockContract(name="session-contract", duration={"nominal": schedule.scenario.horizon_s},
            validated_config_hashes=[configuration_hash(schedule.scenario)]))
    by_goal = {g.name: g for g in schedule.goals.get_items()}
    captured = set()
    for window in windows:
        actions = [a for a in schedule.actions if window["start_s"] <= a.start_s < a.get_end_s() <= window["end_s"]]
        if not actions:
            continue
        node = PlanNode(name="window-" + window["window_id"], level="block", mode="FROZEN", offset_s=window["start_s"])
        groups = {}
        for action in actions:
            target = action.parameters.get("transition_to", action.parameters.get("hold_for", action.goal_id))
            anchor = by_goal.get(target, by_goal[action.goal_id]).parameters.get("batch_anchor_goal_id")
            key = anchor or "control-" + action.goal_id
            groups.setdefault(key, []).append(action)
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
        raise PlannerError("SVLBI_SESSION_INVALID", "Действия вне назначенных окон нельзя включить в сеанс")
    root.provenance = {"schedule_hash": schedule.checked_hash, "content_hash": node_hash(root)}
    validate_node(root)
    return root


class SvlbiWindowScheduler:
    """Физический GDS/SOAP по окнам; SD annual allocation и antennaarray отдельны."""

    SCENARIOS = ("svlbi",)

    def __init__(self, spacecraft_twin=None):
        from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
        self.twin = spacecraft_twin or SoapTwin()
        self.local = GdsScheduler(spacecraft_twin=self.twin)
        self.spec = engine_spec(type(self), "scheduler", "svlbi_windows", repair=True,
            local_window=True, local_quantum=True, block_configuration_revalidation=True,
            physical_checks=True, external_durations=True, hierarchical_session=True)

    def with_twin(self, twin):
        """Окна и полный физический пересчёт используют выбранный L3."""
        from copy import copy
        bound = copy(self)
        bound.twin, bound.local = twin, self.local.with_twin(twin)
        return bound

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        """Проверить результат выбранным локальным L2 и переданным L3."""
        return self.local.check(schedule, twin=twin, dynamics=dynamics,
            revalidate_block_configuration=revalidate_block_configuration)

    def plan(self, intent):
        """Выполнить все окна. Ни один успешный короткий prefix не завершает сеанс."""
        allocation = allocate_session(intent, intent.scenario.config.get("session_windows"))
        progress = None
        while progress is None or progress.status == "PARTIAL":
            progress = refine_next_window(allocation, self.local, self.twin, progress=progress)
        result = progress.schedule if progress.status == "REFINED" else progress.last_attempt
        result.diagnostics["session_windows"] = {"status": progress.status, "history": progress.history,
            "full_horizon_s": intent.scenario.horizon_s, "validated_until_s": progress.provenance["validated_until_s"],
            "allocation_hash": allocation.summary["allocation_hash"],
            "max_gds_grid_cells": max(h["gds_grid_cells"] for h in progress.history),
            "state_mode": "full-prefix-replay; original epoch and initial state"}
        if progress.status == "REFINED":
            result.diagnostics["session_hierarchy"] = session_hierarchy(result, allocation.windows).to_dict()
        return result

    def repair(self, schedule, feedback, *, window_s=None, goal_ids=None, revalidate_block_configuration=False, quantum_s=None):
        """Локальная правка требует явного окна; frozen/past payload сохраняется GDS."""
        if window_s is None:
            raise PlannerError("SVLBI_REPAIR_WINDOW_REQUIRED", "Выберите окно и действия КРСДБ для локального исправления")
        result = self.local.repair(schedule, feedback, window_s=window_s, goal_ids=goal_ids,
            revalidate_block_configuration=revalidate_block_configuration, quantum_s=quantum_s)
        if result.status == "FEASIBLE":
            result.diagnostics["session_hierarchy"] = session_hierarchy(result, result.scenario.config["session_windows"]).to_dict()
        return result
