"""Явные учебные значения для полей; форма приложения не вызывает фабрики demo."""

from copy import deepcopy
from pathlib import Path
from runpy import run_path


def fields_only(value, schema):
    """Оставить только значения, доступные объявленной форме, включая её константы."""
    if schema.get("x-hidden") and schema.get("type") == "object" and "properties" not in schema:
        return deepcopy(value)
    if isinstance(value, dict):
        properties = schema.get("properties")
        if properties is None and isinstance(schema.get("additionalProperties"), dict):
            return {key: fields_only(item, schema["additionalProperties"]) for key, item in value.items()}
        if properties is not None:
            result = {key: fields_only(value[key], rule) for key, rule in properties.items() if key in value}
            for key, rule in properties.items():
                if "const" in rule and key not in result:
                    result[key] = deepcopy(rule["const"])
            return result
    if isinstance(value, list):
        return [
            fields_only(
                item,
                schema.get("prefixItems", [])[i]
                if i < len(schema.get("prefixItems", []))
                else schema.get("items", {}),
            )
            for i, item in enumerate(value)
        ]
    return deepcopy(value)


def physical_inputs():
    source = Path(__file__).resolve().parents[3] / "tutorials/scenarios/10_multistation_delivery.py"
    planner, system = run_path(str(source))["make_experiment"]()
    original = planner.project.get_item("transmitting-spacecraft")
    body = original.to_dict()
    body["scenario"]["config"]["orientation"]["reference_axis_body"] = [0.0, 0.0, 1.0]
    for instrument in body["scenario"]["config"]["system_instruments"].values():
        instrument["observation_contract"]["instrument"]["provenance"] = {
            "source_ref": "Explicit test fixture",
            "kind": "synthetic",
        }
    forms = planner.get_catalogue()["input_forms"]
    body = fields_only(body, forms["spacecraft_model"]["schema"])
    ground = fields_only(
        planner.project.get_item("ground-network").to_dict(), forms["antenna_model"]["schema"]
    )
    ground["scenario"]["frame"] = "ICRF"
    for data, form, name in (
        (body, "spacecraft_model", "own-spacecraft"),
        (ground, "antenna_model", "own-network"),
    ):
        data["name"] = name
        data["provenance"] = {"input_form": form}
    return body, ground, system, deepcopy(original.scenario.config["parameter_registry"])

__test__ = False
