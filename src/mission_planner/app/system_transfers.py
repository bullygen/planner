"""Подготовка связей бортового потока и наземного состояния из закреплённого состава."""

from copy import deepcopy

from mission_planner.domain import ScenarioSnapshot
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.plugins.twin.spacecraft.spacecraft_delivery_clock import (
    ROUTED_CLOCK,
    delivery_clock,
    station_clock,
)
from mission_planner.scenarios.antenna.system_transfers import transfer_target


def transfer_links(bound):
    """Разрешить физические концы связи; unsupported параметры не игнорируются."""
    system = bound["system"]
    connections = {row["id"]: row for row in system["connections"]}
    links = {}
    clocks = {}

    def endpoint(component, role):
        rows = [
            row
            for row in bound["assignments"]
            if row["component_id"] == component and role in row["provided_roles"]
        ]
        if len(rows) != 1:
            raise PlannerError(
                "SYSTEM_TRANSFER_BINDING", "Концу передачи нужен единственный исполнитель роли"
            )
        assignment = rows[0]
        record = bound["inputs"][assignment["input_ref"]]
        description = next(
            row for row in record["description"]["objects"] if row["id"] == assignment["object_id"]
        )
        return {
            **deepcopy(assignment),
            "identity": deepcopy(description["identity"]),
            "scenario": record["snapshot"].get("scenario", {}).get("scenario"),
        }

    for request in system["transfers"]:
        line = connections[request["connection_id"]]
        if line.get("input_ref"):
            raise PlannerError(
                "SYSTEM_LINK_INPUT_UNSUPPORTED",
                "Отдельные параметры линии требуют собственного адаптера; задайте физику передатчика и приёмника",
            )
        tx, rx = endpoint(line["transmitter_id"], "transmitter"), endpoint(line["receiver_id"], "receiver")
        if (
            tx["scenario"] != "spacecraft"
            or rx["scenario"] != "antennaarray"
            or not tx["object_id"].startswith("transmitter:")
            or not rx["object_id"].startswith("station:")
            or tx["input_ref"] == rx["input_ref"]
            or "duration_s" not in request
        ):
            raise PlannerError(
                "SYSTEM_TRANSFER_UNSUPPORTED",
                "Нужны бортовой передатчик, наземная антенна и длительность контакта",
            )
        for instrument in request["instrument_ids"]:
            selected = endpoint(instrument, "instrument")
            if selected["input_ref"] != tx["input_ref"] or selected.get("state_owner_component_id") != tx.get(
                "state_owner_component_id"
            ):
                raise PlannerError(
                    "SYSTEM_TRANSFER_BINDING", "Передаваемые данные должны принадлежать этому аппарату"
                )
        receiver = rx["identity"].get("receiver")
        if receiver is None:
            raise PlannerError("SYSTEM_RECEIVER_INVALID", "Нужна объявленная ёмкость приёмника")
        sender_config = bound["inputs"][tx["input_ref"]]["snapshot"]["scenario"]["config"]
        receiver_config = bound["inputs"][rx["input_ref"]]["snapshot"]["scenario"]["config"]
        if eop_values(sender_config) != eop_values(receiver_config):
            raise PlannerError(
                "SYSTEM_EARTH_ORIENTATION_MISMATCH",
                "Бортовая геометрия и наземное сопровождение должны использовать одно вращение Земли",
            )
        sender = tx["input_ref"]
        if sender not in clocks:
            clocks[sender] = delivery_clock(
                ScenarioSnapshot.from_dict(bound["inputs"][sender]["snapshot"]["scenario"])
            )
        clock = clocks[sender]
        station = rx["object_id"][8:]
        if clock.get("model") == ROUTED_CLOCK and station not in clock["routes"]:
            raise PlannerError(
                "SYSTEM_DELIVERY_ROUTE_MISSING",
                "Для станции не задан маршрут к получателю данных",
                station_id=station,
            )
        links[request["id"]] = {
            "request": deepcopy(request),
            "sender": tx["input_ref"],
            "receiver": rx["input_ref"],
            "target_id": transfer_target(tx),
            "station_id": rx["object_id"][8:],
            "delivery_receiver_id": station_clock(clock, station)["receiver_id"]
            if clock.get("model") == ROUTED_CLOCK
            else station,
            "transmitter_component_id": line["transmitter_id"],
            "receiver_component_id": line["receiver_id"],
            **deepcopy(receiver),
        }
    for sender in {row["sender"] for row in links.values()}:
        receivers = {
            (row["receiver"], row["station_id"]) for row in links.values() if row["sender"] == sender
        }
        if len(receivers) > 1 and clocks[sender].get("model") != ROUTED_CLOCK:
            raise PlannerError(
                "SYSTEM_DELIVERY_ROUTING_UNSUPPORTED",
                "Для нескольких станций одного борта нужны явно объявленные маршруты и часы доставки",
            )
        if len({station for _, station in receivers}) != len(receivers):
            raise PlannerError(
                "SYSTEM_RECEIVER_ID_CONFLICT", "Разным станциям одного борта нужны разные station_id"
            )
    return links
