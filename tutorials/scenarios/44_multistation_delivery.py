"""Две станции: общая запись либо независимые получатели; --run включает настоящие L3.

Учебные постоянные длительности транспорта заданы паспортом. Это адресный
учёт данных и механическое сопровождение, без RF-бюджета и научной генерации.
"""

import argparse
from copy import deepcopy
from pathlib import Path
from runpy import run_path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.parameters import ParameterRegistry, registry_product
from mission_planner.scenarios.antenna.system_transfers import attach_ground_receiver
from mission_planner.scenarios.data_transport.routes import configure_delivery_routes
from mission_planner.scenarios.parameter_passports import attach_passport


def make_experiment(*, separate_receivers=False):
    """Задать последовательные контакты, которые приносят разные части одной записи."""
    helper = Path(__file__).with_name("43_system_downlink.py")
    original, system = run_path(str(helper))["make_experiment"]()
    source = original.project.get_item("transmitting-spacecraft").clone()
    ground = original.project.get_item("ground-network").clone()
    for item in (source, ground):
        item.scenario.horizon_s = 12.0
    source.scenario.config["soap_payload"]["simulation"]["interval"] = 12.0
    source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = 12.0
    source.scenario.config["system_transmitters"]["radio"]["rate_bps"] = 1000.0
    raw = deepcopy(source.scenario.config["parameter_registry"])
    raw["parameters"].append(
        {
            **deepcopy(raw["parameters"][0]),
            "parameter_id": "latency-b",
            "value": 2.0,
            "label": "Учебный срок транспорта второй станции",
        }
    )
    source = attach_passport(source, registry_product(ParameterRegistry.from_dict(raw)))
    source = configure_delivery_routes(
        source,
        {
            "ground-a": {"receiver_id": "science-center", "latency_parameter": "latency"},
            "ground-b": {"receiver_id": "science-center", "latency_parameter": "latency-b"},
        },
    )
    source.name = "transmitting-spacecraft"
    ground = attach_ground_receiver(
        ground,
        station_id="ground-b",
        capacity_bps=1000.0,
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    definition = deepcopy(system.data)
    definition["system_id"] = "multistation-delivery"
    definition["horizon_s"] = 12.0
    definition["observations"][1]["window_s"] = [10.0, 11.0]
    next(row for row in definition["components"] if row["id"] == "ground-b")["roles"].append("receiver")
    definition["connections"].append(
        {"id": "second-ground-link", "transmitter_id": "radio", "receiver_id": "ground-b"}
    )
    definition["transfers"][0].update(window_s=[3.0, 5.0], deadline_s=10.0)
    definition["transfers"].append(
        {
            "id": "deliver-remainder",
            "connection_id": "second-ground-link",
            "observation_ids": ["record-signal"],
            "instrument_ids": ["receiver"],
            "window_s": [6.0, 8.0],
            "duration_s": 2.0,
            "deadline_s": 10.0,
        }
    )
    if separate_receivers:
        for item in (source, ground):
            item.scenario.horizon_s = 15.0
        source.scenario.config["soap_payload"]["simulation"]["interval"] = 15.0
        source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = 15.0
        source.scenario.config["system_transmitters"]["radio"]["rate_bps"] = 2000.0
        source = configure_delivery_routes(
            source,
            {
                "ground-a": {"receiver_id": "receiver-a", "latency_parameter": "latency"},
                "ground-b": {"receiver_id": "receiver-b", "latency_parameter": "latency-b"},
            },
        )
        ground = attach_ground_receiver(
            ground,
            station_id="ground-b",
            capacity_bps=2000.0,
            capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
        )
        definition["horizon_s"] = 15.0
        definition["observations"][1]["window_s"] = [13.0, 14.0]
        definition["observations"].append(
            {**deepcopy(definition["observations"][0]), "id": "second-recording", "window_s": [6.0, 8.0]}
        )
        definition["transfers"][0]["deadline_s"] = 6.0
        definition["transfers"][1].update(
            id="deliver-second", observation_ids=["second-recording"], window_s=[8.0, 10.0], deadline_s=12.0
        )
    experiment = system_product("two-ground-routes", definition)
    project = MissionProject(name="multistation-delivery")
    for item in (source, ground, experiment):
        project.add_item(item)
    return MissionPlanner(project), experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Рассчитать общий план и адресную доставку через две станции"
    )
    parser.add_argument(
        "--separate-receivers", action="store_true", help="Две разные записи независимым получателям"
    )
    args = parser.parse_args()
    planner, system = make_experiment(separate_receivers=args.separate_receivers)
    if not args.run:
        print(
            "Состав:",
            system.name,
            "; независимые получатели" if args.separate_receivers else "; общий science-center",
        )
        return
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    if not result.feasible:
        raise RuntimeError([v.to_dict() for v in result.schedule.violations])
    state = result.twin.final_state["models"]["transmitting-spacecraft"]["resources"]
    amounts = {}
    for row in state["data_receiver_events"]:
        amounts[row["station_id"]] = amounts.get(row["station_id"], 0.0) + row["bytes"]
    expected = 500.0 if args.separate_receivers else 250.0
    assert amounts == {"ground-a": expected, "ground-b": expected}, amounts
    for name, receipt in result.twin.final_state["transfers"].items():
        receiver, instant = ("receiver-a", 6.0) if name == "deliver-recording" else ("receiver-b", 12.0)
        if not args.separate_receivers:
            receiver, instant = "science-center", 10.0
        assert receipt["status"] == "DELIVERED" and receipt["receiver_id"] == receiver
        assert receipt["products"][0]["received_at_s"] == instant
    print("Передано через станции, byte:", amounts)
    print("Доставка:", result.twin.final_state["transfers"])
    print("Научный L4 выключен")


if __name__ == "__main__":
    main()
