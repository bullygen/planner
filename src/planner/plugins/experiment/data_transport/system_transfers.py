"""Борт, общая история наземных станций, подтверждённый бортовой баланс.

Все этапы используют проекции одного расписания. Предварительный бортовой
баланс нужен только для получения орбиты и не сохраняется как доставка.
"""

import math

from planner.domain import Violation
from planner.errors import PlannerError
from planner.plugins.science.spacecraft.coverage.delivery import delivery_receipt
from planner.plugins.science.spacecraft.coverage.masks import union
from planner.plugins.twin.spacecraft.spacecraft_storage import stream_band
from planner.plugins.science.astrometry.trajectories import trajectory_product
from planner.plugins.experiment.data_transport.reception import receiver_admission
from planner.plugins.twin.spacecraft.ephemerides import _native_trajectory, trajectory_from_execution
from planner.storage.local_project_store import digest


def _unknown(message):
    return [
        Violation(name="coupling", code="1468_SYSTEM_TRANSFER_UNCONFIRMED", message=message, severity="unknown")
    ]


def transmission_volumes(execution):
    """Объём по каждой команде из полного ресурсного журнала, включая копии.

    Неполная трасса или неизвестное распределение каналов возвращают None.
    Суммарный уникальный объём не подставляется вместо объёма отдельной линии.
    """
    if execution is None:
        return {}
    actions = {action.name: action for action in execution.schedule.actions if action.kind.startswith('downlink')}
    totals = {name: 0. for name in actions}
    intervals = {name: [] for name in actions}
    for row in execution.feedback.resource_profiles:
        start, end = row.get('start_s'), row.get('time_s')
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in (start, end)) or start >= end:
            continue
        states = row.get('downlink_states', [])
        channel_owners = {}
        for state in states:
            for channel in state.get('channels', []):
                channel_owners.setdefault(channel.get('channel_id'), []).append(state.get('action_id'))
        for state in states:
            name = state.get('action_id')
            if name not in actions:
                continue
            action = actions[name]
            if (start < action.start_s or end > action.get_end_s()
                    or any(start < previous_end and end > previous_start
                           for previous_start, previous_end in intervals[name])):
                totals[name] = None
                continue
            intervals[name].append([start, end])
            channels = state.get('channels')
            if not channels:
                totals[name] = None
                continue
            seen = set()
            for channel in channels:
                identity = channel.get('channel_id')
                value = row.get('downlink_' + str(identity) + '_bytes')
                if (identity not in ('a', 'b') or identity in seen or len(channel_owners[identity]) != 1 or
                        type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                    totals[name] = None
                elif totals[name] is not None:
                    totals[name] += value
                seen.add(identity)
    return {name: totals[name] if union(intervals[name]) == [[action.start_s, action.get_end_s()]] else None
            for name, action in actions.items()}


def assess_delivery(link, execution, native_mapping):
    """Проверить все полосы полного наблюдения и срок по явно заданным FIFO-часам."""
    request = link["request"]
    if execution is None or not execution.success:
        return {"status": "UNKNOWN", "reason": "sender_execution_unconfirmed", "products": []}
    actions = {action.goal_id: action for action in execution.executed_actions}
    planned = {action.goal_id: action for action in execution.schedule.actions}
    products = []
    for observation in request["observation_ids"]:
        names = native_mapping.get(observation, [])
        if len(names) != 1 or names[0] not in actions or names[0] not in planned:
            return {"status": "NOT_DELIVERED", "reason": "observation_not_executed", "products": products}
        action = actions[names[0]]
        expected = planned[names[0]]
        if any(
            getattr(action, key) != getattr(expected, key)
            for key in ("start_s", "duration_s", "target_id", "kind", "resources")
        ):
            return {
                "status": "NOT_DELIVERED",
                "reason": "observation_execution_changed",
                "products": products,
            }
        bands = {stream_band(action, stream) for stream in action.parameters.get("recording_streams", [])}
        if not bands:
            return {"status": "UNKNOWN", "reason": "recording_streams_unknown", "products": products}
        for band in sorted(bands):
            receipt = delivery_receipt(execution, action, band,
                receiver_id=link.get('delivery_receiver_id', link["station_id"]), as_of_s=request['deadline_s'])
            products.append({"observation_id": observation, "band": band, **receipt})
    status = (
        "UNKNOWN"
        if any(row["status"] == "UNKNOWN" for row in products)
        else "NOT_DELIVERED"
        if any(row["status"] == "NOT_DELIVERED" for row in products)
        else "LATE"
        if any(row['status'] == 'LATE' or row["received_at_s"] > request["deadline_s"] for row in products)
        else "DELIVERED"
    )
    return {
        "status": status,
        "deadline_s": request["deadline_s"],
        'receiver_id': link.get('delivery_receiver_id', link['station_id']),
        "products": products,
        "scope": "FIFO products at selected logical receiver under declared transport clocks; RF not evaluated",
    }


def run_transfers(programs, projected, links, simulate, *, keep):
    """Исполнить связанные модели без независимого локального поиска расписаний.

    ``simulate(local, seed=..., keep=..., inputs=...)`` — общая обёртка L3;
    она отвечает за счётчик вызовов, сохранение финальных ответов и входов.
    Возвращаются результаты, причины отсутствия результата и проверки доставки.
    """
    senders = {row["sender"] for row in links.values()}
    receivers = {row["receiver"] for row in links.values()}
    if senders & receivers:
        raise PlannerError("SYSTEM_TRANSFER_CYCLE", "Этот маршрут не поддерживает аппарат как ретранслятор")
    results, failures, trajectories = {}, {}, {}
    for name in sorted(senders):
        local = projected[name]
        if local.status != "FEASIBLE":
            failures[name] = local.violations
            continue
        preliminary = simulate(local, seed=programs[name][0].seed, keep=False)
        step = local.scenario.config["soap_payload"]["simulation"]["output_step"]
        errors = preliminary.feedback.violations
        codes = {v.code for v in errors}
        if preliminary.success:
            orbit = trajectory_from_execution(preliminary, max_gap_s=step)
        elif {"1332_STORAGE_OVERFLOW"} <= codes <= {"1332_STORAGE_OVERFLOW", "0759_OBSERVATION_NOT_EXECUTED"}:
            # Until the receiver tracks this orbit, no data may leave the buffer.
            # Only the final run with admissions can decide whether it overflows.
            orbit = _native_trajectory(preliminary, max_gap_s=step)
        else:
            failures[name] = errors or _unknown("Не подтверждена исходная орбита отправителя")
            continue
        trajectories[name] = trajectory_product("system-trajectory-" + orbit.identity[:20], orbit)
    for name in sorted(receivers):
        local = projected[name]
        relevant = [row for row in links.values() if row["receiver"] == name]
        if local.status != "FEASIBLE":
            failures[name] = local.violations
            continue
        if any(row["sender"] not in trajectories for row in relevant):
            failures[name] = _unknown("Сопровождение требует подтверждённых траекторий всех отправителей")
            continue
        inputs = {row["target_id"]: trajectories[row["sender"]] for row in relevant}
        results[name] = simulate(local, seed=programs[name][0].seed, keep=keep, inputs=inputs)
    for name in sorted(senders):
        if name not in trajectories:
            continue
        relevant = [row for row in links.values() if row["sender"] == name]
        if any(row["receiver"] not in results or not results[row["receiver"]].success for row in relevant):
            failures[name] = _unknown("Поток не подтверждён: наземное сопровождение не завершено")
            continue
        permissions = {}
        for row in relevant:
            permission = receiver_admission(
                "pending",
                results[row["receiver"]],
                trajectories[name],
                target_id=row["target_id"],
                station_id=row["station_id"],
                capacity_bps=row["capacity_bps"],
                capacity_source=row["capacity_source"],
            )
            permission.name = "system-permission-" + digest(permission.data)[:20]
            previous = permissions.get(row["station_id"])
            if previous is not None and previous.to_dict() != permission.to_dict():
                raise PlannerError(
                    "SYSTEM_RECEIVER_CONFLICT", "Станция получила несовместимые допуски одного отправителя"
                )
            permissions[row["station_id"]] = permission
        results[name] = simulate(projected[name], seed=programs[name][0].seed, keep=keep, inputs=permissions)
    reports = {
        key: assess_delivery(row, results.get(row["sender"]), programs[row["sender"]][1])
        for key, row in links.items()
    }
    volumes = {name: transmission_volumes(result) for name, result in results.items() if name in senders}
    for key, report in reports.items():
        source = links[key]['sender']
        names = programs[source][1].get(key, [])
        amount = volumes.get(source, {}).get(names[0]) if len(names) == 1 else None
        report.update(sent_bytes=amount, sent_volume_scope='channel payload including copies and initial bytes; not unique science volume')
    return results, failures, reports
