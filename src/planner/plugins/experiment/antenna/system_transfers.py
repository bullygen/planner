"""Наземный приёмник в общей программе использует состояние научной антенны."""

import math
from copy import deepcopy

from planner.domain import ObservationGoal
from planner.errors import PlannerError
from planner.physics.antenna.antenna import DRIVE_TIME_TOLERANCE_S, receiver_beam_margin
from planner.runtime.system.timing import request_windows


def receiver_configuration(station):
    """Вернуть явную ёмкость приёмника; её отсутствие не заменяется бесконечностью."""
    value = station.get("receiver")
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or value.keys() - {"capacity_bps", "capacity_source", "beam_deg", "pointing_error_deg", "pointing_source"}
        or not {"capacity_bps", "capacity_source"} <= value.keys()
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


def attach_ground_receiver(intent, *, station_id, capacity_bps, capacity_source,
                           beam_deg=None, pointing_error_deg=None, pointing_source=None):
    """Добавить приём данных существующей станции без второго состояния её привода."""
    result = intent.clone()
    selected = [row for row in result.scenario.config["stations"] if row["station_id"] == station_id]
    if len(selected) != 1:
        raise PlannerError("SYSTEM_RECEIVER_INVALID", "Нужна единственная станция из этого входа")
    selected[0]["receiver"] = {"capacity_bps": capacity_bps, "capacity_source": capacity_source}
    if any(v is not None for v in (beam_deg, pointing_error_deg, pointing_source)):
        selected[0]["receiver"].update(beam_deg=beam_deg, pointing_error_deg=pointing_error_deg, pointing_source=pointing_source)
        receiver_beam_margin(selected[0])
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


def station_limits(native, mapping, driver, dependencies):
    """Measure a necessary lower bound for the first action on each physical drive."""
    from inspect import unwrap

    from planner.physics.antenna.antenna import initial_drive_state
    from planner.physics.astrometry.geometry import eop_values
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    scene = native.scenario
    if type(unwrap(driver)) is not AntennaTwin or driver.trajectories or 'antenna_execution' in scene.config:
        return
    sources = {row['source_id']: row for row in scene.config['sources']}
    goals = {common: native.goals.items[names[0]] for common, names in mapping.items()}
    for station in scene.config['stations']:
        uses = {name: goal for name, goal in goals.items() if station['station_id'] in goal.resources}
        if not uses or any(g.kind not in ('science_scan', 'calibration_scan', 'receive') for g in uses.values()):
            continue
        # A required predecessor on this same station precludes starting in the parked state.
        following = {after for before, after in dependencies if before in uses}
        targets = {g.target_id for name, g in uses.items() if name not in following}
        settle = station['settle_s']
        earliest = settle
        if targets and targets <= sources.keys():
            try:
                earliest = min(driver.station_transition(
                    station, initial_drive_state(station), sources[target], scene.epoch_utc, 0., eop_values(scene.config)
                )['duration_s'] for target in sorted(targets))
            except PlannerError:
                # The full model reports an unconfirmed turn with the actual scheduled state.
                pass
        operations = {}
        for name, goal in uses.items():
            first = min((w.start_s for w in goal.windows), default=0.)
            last = max((w.end_s for w in goal.windows), default=scene.horizon_s)
            operations[name] = (goal.duration_s, (first, last))
        yield max(0., earliest - DRIVE_TIME_TOLERANCE_S), settle, operations


def contact_groups(scenario):
    records = scenario.config.get('system_programs', {})
    stations = {}
    for identity, link in scenario.config.get('system_transfers', {}).items():
        request = link['request']
        contacts = stations.setdefault((link['receiver'], link['station_id']), {})
        contacts[identity] = (request.get('duration_s'), request.get('window_s', (0., scenario.horizon_s)))
    for (receiver, station_id), contacts in stations.items():
        scene = records[receiver]['intent']['scenario']
        if scene['scenario'] == 'antennaarray' and scene['profile']['twin'] == 'antenna':
            station = next(s for s in scene['config']['stations'] if s['station_id'] == station_id)
            yield station['settle_s'], contacts


def install_contact_settling(problem, scenario, goal_indices, station_groups=None):
    """Require the physical settling time in either order of two uses of a station."""
    from itertools import combinations

    quantum = scenario.time_quantum_s
    pairs = {}
    for settle, operations in contact_groups(scenario) if station_groups is None else station_groups:
        if settle <= DRIVE_TIME_TOLERANCE_S:
            continue
        present = sorted(operations.keys() & goal_indices.keys(), key=goal_indices.get)
        for a, b in combinations(present, 2):
            (duration_a, aw), (duration_b, bw) = operations[a], operations[b]
            if aw[1] + settle <= bw[0] or bw[1] + settle <= aw[0]:
                continue
            pair = (goal_indices[a], goal_indices[b], duration_a, duration_b)
            pairs[pair] = max(settle, pairs.get(pair, 0.))
    for (a, b, duration_a, duration_b), settle in pairs.items():
        def separated(left, right, da=duration_a, db=duration_b, gap=settle):
            if left.omitted or right.omitted:
                return 1.
            left_end = left.end * quantum if da is None else left.start * quantum + da
            right_end = right.end * quantum if db is None else right.start * quantum + db
            return float(left_end + gap <= right.start * quantum + DRIVE_TIME_TOLERANCE_S or
                         right_end + gap <= left.start * quantum + DRIVE_TIME_TOLERANCE_S)
        problem.add_pair_suitability(a, b, separated)
