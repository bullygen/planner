"""Наземный приёмник в общей программе использует состояние научной антенны."""

import math
from copy import deepcopy

from planner.domain import ObservationGoal
from planner.errors import PlannerError
from planner.runtime.system_timing import request_windows


def receiver_configuration(station):
    """Вернуть явную ёмкость приёмника; её отсутствие не заменяется бесконечностью."""
    value = station.get("receiver")
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"capacity_bps", "capacity_source"}
        or type(value["capacity_bps"]) not in (int, float)
        or not math.isfinite(value["capacity_bps"])
        or value["capacity_bps"] <= 0
        or not isinstance(value["capacity_source"], str)
        or not value["capacity_source"].strip()
    ):
        raise PlannerError(
            "SYSTEM_RECEIVER_INVALID", "Нужны положительная ёмкость приёмника в bit/s и её происхождение"
        )
    return deepcopy(value)


def attach_ground_receiver(intent, *, station_id, capacity_bps, capacity_source):
    """Добавить приём данных существующей станции без второго состояния её привода."""
    result = intent.clone()
    selected = [row for row in result.scenario.config["stations"] if row["station_id"] == station_id]
    if len(selected) != 1:
        raise PlannerError("SYSTEM_RECEIVER_INVALID", "Нужна единственная станция из этого входа")
    selected[0]["receiver"] = {"capacity_bps": capacity_bps, "capacity_source": capacity_source}
    receiver_configuration(selected[0])
    return result


def transfer_target(transmitter):
    """Цель сопровождения соответствует физическому носителю передатчика."""
    owner = transmitter.get("state_owner_component_id")
    if not owner:
        raise PlannerError("SYSTEM_TRANSFER_UNSUPPORTED", "Нужно состояние носителя передатчика")
    return "system-carrier:" + owner


def prepare_transfers(source, context, goals):
    """Подготовить receive на общей сетке; траектория поступает из расчёта отправителя."""
    lines = {row["id"]: row for row in context.system["connections"]}
    for request in context.system["transfers"]:
        line = lines[request["connection_id"]]
        tx = context.endpoint(line["transmitter_id"], "transmitter")
        rx = context.endpoint(line["receiver_id"], "receiver")
        if (
            rx["input_ref"] != context.input_ref
            or not rx["object_id"].startswith("station:")
            or not isinstance(request.get("duration_s"), (int, float))
        ):
            raise PlannerError(
                "SYSTEM_TRANSFER_UNSUPPORTED", "Приём требует станции и заданной длительности контакта"
            )
        station = rx["object_id"][8:]
        if not receiver_configuration(
            next(row for row in source.scenario.config["stations"] if row["station_id"] == station)
        ):
            raise PlannerError("SYSTEM_RECEIVER_INVALID", "У станции не объявлен приём данных")
        goals.add(
            ObservationGoal(
                name=request["id"],
                kind="receive",
                target_id=transfer_target(tx),
                resources=[station],
                duration_s=request["duration_s"],
                optional=False,
                windows=request_windows(request),
            )
        )


def install_contact_settling(problem, scenario, goal_indices):
    """Expose the native antenna's settling lower bound to GDS in either contact order."""
    from itertools import combinations
    records = scenario.config.get('system_programs', {})
    separation = []
    stations = {}
    for identity, link in scenario.config.get('system_transfers', {}).items():
        stations.setdefault((link['receiver'], link['station_id']), []).append((identity, link))
    for (receiver, station_id), contacts in stations.items():
        scene = records[receiver]['intent']['scenario']
        if scene['scenario'] != 'antennaarray' or scene['profile']['twin'] != 'antenna':
            continue
        station = next(s for s in scene['config']['stations'] if s['station_id'] == station_id)
        gap = math.ceil(station['settle_s'] / scenario.time_quantum_s)
        if not gap:
            continue
        for (a, first), (b, second) in combinations(contacts, 2):
            if first['target_id'] == second['target_id']:
                continue
            aw, bw = (contact['request'].get('window_s', (0., scenario.horizon_s)) for contact in (first, second))
            if aw[1] + station['settle_s'] <= bw[0] or bw[1] + station['settle_s'] <= aw[0]:
                continue
            def separated(left, right, slots=gap):
                return float(left.omitted or right.omitted or left.end + slots <= right.start or right.end + slots <= left.start)
            left, right = goal_indices[a], goal_indices[b]
            problem.add_pair_suitability(left, right, separated)
            separation.append((left, right, station['settle_s']))
    return separation


def initial_contact_order(compiled, initial, goals, separation):
    """Apply the station settling bound to the contact order of the greedy proposal."""
    starts = {}
    for left, right, _ in separation:
        for index in (left, right):
            if index not in starts:
                columns = compiled.domain_columns(index)
                choice = initial[index]
                starts[index] = (None if memoryview(columns['omitted'])[choice]
                                 else memoryview(columns['start'])[choice])
    rules = []
    for left, right, gap in separation:
        if starts[left] is None or starts[right] is None:
            continue
        if (starts[right], right) < (starts[left], left):
            left, right = right, left
        rules.append({'expression': {'before': goals[left].name, 'after': goals[right].name, 'min_gap_s': gap}})
    return rules
