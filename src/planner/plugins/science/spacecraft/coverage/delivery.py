"""Доступность целой записи у выбранного получателя по адресным долям FIFO."""

from planner.errors import PlannerError
from planner.physics.data_transport.coverage import complete_receipt_time, received_intervals
from planner.plugins.science.spacecraft.coverage.masks import intersect
from planner.plugins.twin.spacecraft.radio.delivery_clock import ROUTED_CLOCK
from planner.ports.schema import finite_number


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


def recording_streams(action, band):
    bands = action.parameters.get("bands", [])
    default = bands[0] if len(bands) == 1 else None
    return [s for s in action.parameters.get('recording_streams', []) if s.get('band', default) == band]


def _records(execution, action, band, receiver_id, streams=None):
    resource = execution.final_state.get("resources", {})
    clock = resource.get("data_delivery_clock", {})
    if resource.get("storage_order") != "fifo":
        return None
    if clock.get("model") == ROUTED_CLOCK:
        choices = {row["receiver_id"] for row in clock["routes"].values()}
        receiver = next(iter(choices)) if receiver_id is None and len(choices) == 1 else receiver_id
        if receiver is None or receiver not in choices or clock.get("status") != "ROUTED" or "data_receiver_events" not in resource:
            return None
        events = [row for row in resource["data_receiver_events"] if _affects(row, receiver)]
    else:
        receiver = clock.get("receiver_id")
        if (receiver is None or receiver_id is not None and receiver_id != receiver
                or clock.get("status") != "VALID" or "data_delivery_events" not in resource):
            return None
        events = resource["data_delivery_events"]
    if streams is None:
        streams = recording_streams(action, band)
    groups = {i for stream in streams for i, fraction in enumerate(stream['group_fractions']) if fraction > 0}
    if not groups:
        return None
    records = {group: [] for group in sorted(groups)}
    uncertain = set()
    for row in events:
        if row["action_id"] != action.name or row["band"] != band or row["group_index"] not in records:
            continue
        if (not finite_number(row.get("start_s")) or not finite_number(row.get("end_s"))
                or row["end_s"] <= row["start_s"]):
            raise PlannerError("DELIVERY_RECEIPT_INVALID", "Нужен корректный интервал формирования данных")
        if _known(row):
            records[row["group_index"]].append(row)
        else:
            uncertain.add(row["group_index"])
    return [(rows, group in uncertain) for group, rows in records.items()]


def delivered_intervals(execution, action, band, *, receiver_id=None, as_of_s=None):
    """Подтверждённые целые фрагменты экспозиции к сроку у выбранного получателя.

    Полосы SSD пересекаются; адресные доли и копии объединяются без удвоения.
    None означает, что подтверждённых интервалов нет и остаются неизвестные
    часы/распределение. Непустой список — гарантированно доступная часть записи.
    """
    records = _records(execution, action, band, receiver_id)
    return _intervals(action, records, execution.schedule.snapshot.horizon_s if as_of_s is None else as_of_s)


def _intervals(action, records, instant):
    if records is None:
        return None
    result = intersect(received_intervals(rows, start_s=action.start_s, end_s=action.get_end_s(), as_of_s=instant)
                       for rows, _ in records)
    return None if not result and any(incomplete for _, incomplete in records) else result


def packet_delivery(execution, action, band, receiver_id, streams, usable):
    """Срок получения всего пакета и доступные части к концу горизонта по тем же событиям."""
    records = _records(execution, action, band, receiver_id, streams)
    return _receipt(execution, action, records, None), _intervals(action, records, execution.schedule.snapshot.horizon_s) if usable else []


def delivery_receipt(execution, action, band, *, receiver_id=None, as_of_s=None):
    """Полный продукт и первый подтверждённый срок готовности.

    При неизвестном дополнительном пути известное время является верхней
    границей: time_is_upper_bound=True. Срок, который раньше этой границы,
    не объявляется нарушенным при неизвестной альтернативе. as_of_s позволяет
    явно проверить deadline; без него сохраняется полный прогноз прихода.
    """
    if as_of_s is not None and (not finite_number(as_of_s)):
        raise PlannerError("DELIVERY_RECEIPT_INVALID", "Нужен конечный срок проверки")
    records = _records(execution, action, band, receiver_id)
    return _receipt(execution, action, records, as_of_s)


def _receipt(execution, action, records, as_of_s):
    unknown = {"status": "UNKNOWN", "received_at_s": None, "reason": "arrival_clock_or_recording_lineage_unavailable"}
    if records is None:
        return unknown
    latest, uncertain, missing_unknown, missing_known = None, False, False, False
    for known, incomplete in records:
        uncertain |= incomplete
        instant = complete_receipt_time(known, start_s=action.start_s, end_s=action.get_end_s())
        if instant is None:
            missing_known |= not incomplete
            missing_unknown |= incomplete
        else:
            latest = instant if latest is None else max(latest, instant)
    if missing_known:
        return {"status": "NOT_DELIVERED", "received_at_s": None, "reason": "not_fully_transmitted_in_forecast"}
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
