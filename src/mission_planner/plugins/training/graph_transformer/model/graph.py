"""Общий sparse constraint graph L1/L2: goals, resource hubs, global context.

Resource mutex кодируется incidence edges к hub, без квадратичной clique всех
пар целей. Precedence — реальные directed edges. Static graph хранится один
раз на instance; prefix меняет decoder state/mask, не копирует graph/telemetry.
"""

import math

import numpy as np

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.plugins.training.graph_transformer.environment.features import (
    initial_state,
    measured_state,
)

FEATURE_SCHEMA = "planning-graph-1.2"
NODE_FEATURES = ["duration_s", "duration_over_horizon", "priority", "first_window_start_s", "last_window_end_s",
                 "total_window_s", "window_count", "resource_count", "optional", "enabled", "target_x", "target_y", "target_z",
                 "target_present", "additional_power_w", "power_present", "propellant_flow_kg_s", "flow_present",
                 "band_count", "resource_hub", "resource_initial_az_deg", "resource_initial_el_deg", "resource_position_present",
                 "resource_initial_az_velocity_deg_s", "resource_initial_el_velocity_deg_s", "resource_state_time_s"]
STATE_FEATURES = ["elapsed_s", "remaining_s", "selected_fraction", "available_resource_fraction", "battery_charge_ah",
                  "battery_reserve_margin_ah", "memory_free_bytes", "temperature_k", "propellant_kg",
                  *[f"quaternion_{i}" for i in range(4)], *[f"angular_velocity_{i}" for i in range(3)],
                  *[f"position_km_{i}" for i in range(3)], *[f"velocity_km_s_{i}" for i in range(3)],
                  "wheel_momentum_max_nms", "elevation_margin_deg"]
EDGE_FEATURES = ["self", "global", "resource_incidence", "precedence", "reverse_precedence", "min_gap_s"]


def require_graph_schema(graph):
    """Не переобозначать старые instances новой схемой и не подавать их в новые веса."""
    if (graph.get("schema") != FEATURE_SCHEMA
            or any(len(row) != len(NODE_FEATURES) for row in graph.get("node_features", []))
            or any(len(row) != len(EDGE_FEATURES) for row in graph.get("edge_features", []))):
        raise PlannerError("TRAINING_SCHEMA_UNSUPPORTED", "Граф несовместим с текущей схемой признаков; пересоздайте instances/dataset на сервере",
                           expected_schema=FEATURE_SCHEMA, observed_schema=graph.get("schema"))


def build_graph(intent, *, plugins=None):
    """Применить установленный encoder общей схемы независимо от scenario ID."""
    from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
    graph = training_domain(intent.scenario.scenario, plugins=plugins).build_graph(intent)
    require_graph_schema(graph)
    return graph


def common_graph(intent):
    """Построить сериализуемый graph и словарь типов; здесь нет обученных весов."""
    scenario, goals = intent.scenario, intent.goals.get_items()
    if not goals:
        raise PlannerError("TRAINING_GRAPH_EMPTY", "Граф должен содержать хотя бы одну цель")
    sources = {s["source_id"]: s for s in scenario.config.get("sources", [])}
    nodes, types, goal_ids, groups = [], [], [], []
    for goal in goals:
        source = sources.get(goal.target_id)
        target = unit_direction(source["ra_rad"], source["dec_rad"]).tolist() if source else [0., 0., 0.]
        windows = goal.windows
        parameters = goal.parameters
        nodes.append([goal.duration_s, goal.duration_s / scenario.horizon_s, goal.priority,
                      min((w.start_s for w in windows), default=0.), max((w.end_s for w in windows), default=scenario.horizon_s),
                      sum(w.end_s - w.start_s for w in windows) if windows else scenario.horizon_s, len(windows),
                      len(goal.resources), float(goal.optional), float(source.get("enabled", True)) if source else 1., *target,
                      float(source is not None), float(parameters.get("additional_power_w", 0.)), float("additional_power_w" in parameters),
                      float(parameters.get("propellant_flow_kg_s", 0.)), float("propellant_flow_kg_s" in parameters),
                      len(parameters.get("bands", [])), 0., 0., 0., 0., 0., 0., 0.])
        types.append(f"{scenario.scenario}:{goal.kind}")
        goal_ids.append(goal.name)
        groups.append(goal.kind)
    resources = sorted({r for goal in goals for r in goal.resources})
    stations = {s["station_id"]: s for s in scenario.config.get("stations", [])}
    checkpoint = None
    if scenario.scenario == "antennaarray":
        from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
        checkpoint = execution_checkpoint(scenario)
    hubs = {}
    for resource in resources:
        hubs[resource] = len(nodes)
        row = [0.] * len(NODE_FEATURES)
        row[NODE_FEATURES.index("resource_hub")] = 1.
        if resource in stations and "initial_state" in stations[resource]:
            state = checkpoint["resume_states"][resource] if checkpoint else stations[resource]["initial_state"]
            row[NODE_FEATURES.index("resource_initial_az_deg")] = state["az_deg"]
            row[NODE_FEATURES.index("resource_initial_el_deg")] = state["el_deg"]
            row[NODE_FEATURES.index("resource_position_present")] = 1.
            row[NODE_FEATURES.index("resource_initial_az_velocity_deg_s")] = state.get("az_velocity_deg_s", 0.)
            row[NODE_FEATURES.index("resource_initial_el_velocity_deg_s")] = state.get("el_velocity_deg_s", 0.)
            row[NODE_FEATURES.index("resource_state_time_s")] = state.get("ready_s", 0.)
        nodes.append(row)
        types.append(f"{scenario.scenario}:resource")
    global_node = len(nodes)
    nodes.append([0.] * len(NODE_FEATURES))
    types.append(f"{scenario.scenario}:global")
    edges, attributes = [], []

    def add(source, target, kind, gap=0.):
        """Edge type и физический min gap хранятся отдельно от обучаемого embedding."""
        edges.append([source, target])
        row = [0.] * len(EDGE_FEATURES)
        row[EDGE_FEATURES.index(kind)] = 1.
        row[-1] = gap
        attributes.append(row)

    for node in range(len(nodes)):
        add(node, node, "self")
        if node != global_node:
            add(node, global_node, "global")
            add(global_node, node, "global")
    for index, goal in enumerate(goals):
        for resource in goal.resources:
            add(index, hubs[resource], "resource_incidence")
            add(hubs[resource], index, "resource_incidence")
    ids = {goal.name: index for index, goal in enumerate(goals)}
    constraint_types = set()
    for constraint in scenario.config.get("constraints", []):
        expression = constraint["expression"]
        constraint_types.add(expression["kind"])
        if expression["kind"] == "precedence":
            before, after = ids[expression["before"]], ids[expression["after"]]
            add(before, after, "precedence", expression.get("min_gap_s", 0.))
            add(after, before, "reverse_precedence", expression.get("min_gap_s", 0.))
    if not np.isfinite(nodes).all() or not np.isfinite(attributes).all():
        raise PlannerError("TRAINING_FEATURE_INVALID", "В graph есть неконечные числовые признаки")
    return {"schema": FEATURE_SCHEMA, "node_features": nodes, "node_types": types, "edges": edges, "edge_features": attributes,
            "goal_ids": goal_ids, "goal_groups": groups, "global_node": global_node,
            "constraint_types": sorted(constraint_types), "scenario": scenario.scenario,
            "domain_version": "1.0", "horizon_s": scenario.horizon_s}


def prefix_state(intent, prefix, telemetry=(), *, plugins=None):
    """Последние известные значения + missing flags; будущее состояние не угадывается."""
    initial = dict(initial_state(intent.scenario, plugins=plugins))
    initial_time = initial.get("elapsed_s", 0.)
    if isinstance(initial_time, bool) or not isinstance(initial_time, (int, float)) or not math.isfinite(initial_time) or not 0 <= initial_time <= intent.scenario.horizon_s:
        raise PlannerError("TRAINING_FEATURE_INVALID", "Время исходного состояния должно лежать внутри горизонта")
    elapsed = max(initial_time, max((a.get_end_s() for a in prefix), default=initial_time))
    values = initial if elapsed == initial_time else {}
    for row in sorted(telemetry, key=lambda r: r.get("time_s", 0.)):
        if row.get("time_s", 0.) < initial_time:
            continue  # История до исходного snapshot не заменяет его состояние.
        if row.get("time_s", 0.) > elapsed:
            break
        values.update(measured_state(intent.scenario, row, plugins=plugins))
    values.update(elapsed_s=elapsed, remaining_s=intent.scenario.horizon_s - elapsed,
                  selected_fraction=len(prefix) / max(1, len(intent.goals.get_items())))
    output = []
    for key in STATE_FEATURES:
        value = values.get(key)
        present = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
        output.extend((float(value) if present else 0., float(present)))
    return output


def fit_normalization(graphs, states):
    """Mean/std/min/max только train split; constant columns сохраняют scale=1."""
    output = {}
    for key, rows in (("node", [row for graph in graphs for row in graph["node_features"]]),
                      ("edge", [row for graph in graphs for row in graph["edge_features"]]), ("state", states)):
        array = np.asarray(rows, dtype=float)
        if array.ndim != 2 or not len(array) or not np.isfinite(array).all():
            raise PlannerError("TRAINING_FEATURE_INVALID", "Нужны конечные train features для нормировки")
        scale = array.std(axis=0)
        output[key] = {"mean": array.mean(axis=0).tolist(), "scale": np.where(scale > 0, scale, 1.).tolist(),
                       "minimum": array.min(axis=0).tolist(), "maximum": array.max(axis=0).tolist()}
    return output


class RunningStatistics:
    """Потоковые mean/variance по Chan: объём памяти зависит только от числа признаков."""

    def __init__(self):
        self.count = 0

    def add(self, rows):
        """Объединить статистики очередного блока без хранения старых samples."""
        array = np.asarray(rows, dtype=float)
        if not array.size:
            return
        if array.ndim != 2 or not np.isfinite(array).all():
            raise PlannerError("TRAINING_FEATURE_INVALID", "Ожидаются конечные двумерные признаки")
        size, mean, second = len(array), array.mean(0), ((array - array.mean(0)) ** 2).sum(0)
        if not self.count:
            self.mean, self.second, self.minimum, self.maximum = mean, second, array.min(0), array.max(0)
        else:
            delta = mean - self.mean
            self.second += second + delta ** 2 * self.count * size / (self.count + size)
            self.mean += delta * size / (self.count + size)
            self.minimum = np.minimum(self.minimum, array.min(0))
            self.maximum = np.maximum(self.maximum, array.max(0))
        self.count += size

    def export(self):
        """Population variance для нормировки; constant features получают scale=1."""
        if not self.count:
            raise PlannerError("TRAINING_SPLIT_EMPTY", "Train split не содержит признаков")
        scale = np.sqrt(self.second / self.count)
        return {"count": self.count, "mean": self.mean.tolist(), "scale": np.where(scale > 0, scale, 1.).tolist(),
                "minimum": self.minimum.tolist(), "maximum": self.maximum.tolist()}
