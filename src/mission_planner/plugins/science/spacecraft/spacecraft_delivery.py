"""Доступность целой записи у выбранного получателя по адресным долям FIFO."""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.data_transport.coverage import complete_receipt_time, received_intervals
from mission_planner.plugins.science.spacecraft.spacecraft_masks import intersect
from mission_planner.plugins.twin.spacecraft.spacecraft_delivery_clock import ROUTED_CLOCK


def _receiver(clock, requested):
    if clock.get("model") != ROUTED_CLOCK:
        return clock.get("receiver_id") if requested is None else requested
    choices = {row["receiver_id"] for row in clock["routes"].values()}
    if requested is None:
        return next(iter(choices)) if len(choices) == 1 else None
    return requested if requested in choices else None


def _affects(row, receiver):
    if row.get("receiver_id") == receiver:
        return True
    if row.get("receiver_id") is not None:
        return False
    possible = row.get("possible_receiver_ids")
    return possible is None or receiver in possible


def _known(row):
    return (
        row.get("coverage_status", row.get("routing_status", "KNOWN")) == "KNOWN"
        and row.get("received_start_s") is not None
        and row.get("received_end_s") is not None
    )


def receiver_history_complete(resource, receiver_id):
    """Полнота часов и распределения для показателей AoI; не признак доставки."""
    clock = resource.get("data_delivery_clock", {})
    if resource.get("storage_order") != "fifo":
        return False
    if any(
        row["bytes"] > 0 and _affects(row, receiver_id)
        for row in resource.get("data_receiver_initial_events", [])
    ):
        return False  # Получены исходные байты без идентичности наблюдения или времени формирования.
    if clock.get("model") != ROUTED_CLOCK:
        return (
            clock.get("status") == "VALID"
            and clock.get("receiver_id") == receiver_id
            and "data_delivery_events" in resource
        )
    if clock.get("status") != "ROUTED" or "data_receiver_events" not in resource:
        return False
    routes = [row for row in clock["routes"].values() if row["receiver_id"] == receiver_id]
    return (
        bool(routes)
        and all(row["status"] == "VALID" for row in routes)
        and all(_known(row) for row in resource.get("data_receiver_events", []) if _affects(row, receiver_id))
    )


def _records(execution, action, band, receiver_id):
    resource = execution.final_state.get("resources", {})
    clock = resource.get("data_delivery_clock", {})
    receiver = _receiver(clock, receiver_id)
    routed = clock.get("model") == ROUTED_CLOCK
    if resource.get("storage_order") != "fifo" or receiver is None:
        return None
    if routed:
        if clock.get("status") != "ROUTED" or "data_receiver_events" not in resource:
            return None
        events = [row for row in resource["data_receiver_events"] if _affects(row, receiver)]
    else:
        if (
            clock.get("status") != "VALID"
            or clock.get("receiver_id") != receiver
            or "data_delivery_events" not in resource
        ):
            return None
        events = resource["data_delivery_events"]
    selected = [
        stream
        for stream in action.parameters.get("recording_streams", [])
        if stream.get(
            "band",
            action.parameters.get("bands", [None])[0]
            if len(action.parameters.get("bands", [])) == 1
            else None,
        )
        == band
    ]
    groups = {
        index
        for stream in selected
        for index, fraction in enumerate(stream["group_fractions"])
        if fraction > 0
    }
    if not groups:
        return None
    records = {
        group: [
            row
            for row in events
            if row["action_id"] == action.name and row["band"] == band and row["group_index"] == group
        ]
        for group in sorted(groups)
    }
    for rows in records.values():
        for row in rows:
            if (
                any(
                    type(row.get(key)) not in (int, float) or not math.isfinite(row[key])
                    for key in ("start_s", "end_s")
                )
                or row["end_s"] <= row["start_s"]
            ):
                raise PlannerError(
                    "DELIVERY_RECEIPT_INVALID", "Нужен корректный интервал формирования данных"
                )
    return records


def delivered_intervals(execution, action, band, *, receiver_id=None, as_of_s=None):
    """Подтверждённые целые фрагменты экспозиции к сроку у выбранного получателя.

    Полосы SSD пересекаются; адресные доли и копии объединяются без удвоения.
    None означает, что подтверждённых интервалов нет и остаются неизвестные
    часы/распределение. Непустой список — гарантированно доступная часть записи.
    """
    records = _records(execution, action, band, receiver_id)
    if records is None:
        return None
    instant = execution.schedule.scenario.horizon_s if as_of_s is None else as_of_s
    known = [[row for row in rows if _known(row)] for rows in records.values()]
    result = intersect(
        [
            received_intervals(rows, start_s=action.start_s, end_s=action.get_end_s(), as_of_s=instant)
            for rows in known
        ]
    )
    if not result and any(not _known(row) for rows in records.values() for row in rows):
        return None
    return result


def delivery_receipt(execution, action, band, *, receiver_id=None, as_of_s=None):
    """Полный продукт и первый подтверждённый срок готовности.

    При неизвестном дополнительном пути известное время является верхней
    границей: time_is_upper_bound=True. Срок, который раньше этой границы,
    не объявляется нарушенным при неизвестной альтернативе. as_of_s позволяет
    явно проверить deadline; без него сохраняется полный прогноз прихода.
    """
    if as_of_s is not None and (type(as_of_s) not in (int, float) or not math.isfinite(as_of_s)):
        raise PlannerError("DELIVERY_RECEIPT_INVALID", "Нужен конечный срок проверки")
    unknown = {
        "status": "UNKNOWN",
        "received_at_s": None,
        "reason": "arrival_clock_or_recording_lineage_unavailable",
    }
    records = _records(execution, action, band, receiver_id)
    if records is None:
        return unknown
    latest, uncertain, missing_unknown, missing_known = None, False, False, False
    for rows in records.values():
        known = [row for row in rows if _known(row)]
        incomplete = len(known) != len(rows)
        uncertain |= incomplete
        instant = complete_receipt_time(known, start_s=action.start_s, end_s=action.get_end_s())
        if instant is None:
            missing_unknown |= incomplete
            missing_known |= not incomplete
        else:
            latest = instant if latest is None else max(latest, instant)
    if missing_known:
        return {
            "status": "NOT_DELIVERED",
            "received_at_s": None,
            "reason": "not_fully_transmitted_in_forecast",
        }
    if missing_unknown:
        return unknown
    if as_of_s is not None and latest > as_of_s and uncertain:
        return unknown | {"known_arrival_bound_s": latest}
    routed = execution.final_state["resources"]["data_delivery_clock"].get("model") == ROUTED_CLOCK
    return {
        "status": "LATE" if as_of_s is not None and latest > as_of_s else "DELIVERED",
        "received_at_s": latest,
        "reason": None,
        **({"time_is_upper_bound": uncertain} if routed else {}),
        "scope": "complete_product_at_selected_receiver_under_declared_route_clocks"
        if routed
        else "complete_product_at_common_receiver_under_declared_constant_delay_model",
    }
