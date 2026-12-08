"""Каталоги состояния используются одинаково формой и проверкой сохранённого опыта."""
from copy import deepcopy

from tests.planner.antenna.system_program_cases import observing_system


def test_saving_state_conditions_checks_model_fields_without_running_models():
    planner, _, system = observing_system()
    original = planner.project.to_dict()
    value = system.to_dict()
    value["name"] = "bad-state-field"
    value["data"]["state_conditions"] = [
        {
            "name": "state",
            "component_id": "antenna-0",
            "state_source": "antenna_station",
            "goal_ids": ["common-first"],
            "phase": "precondition",
            "expression": {
                "kind": "threshold",
                "field": "charge",
                "operator": ">=",
                "value": 0.0,
                "unit": "C",
            },
        }
    ]
    result = planner.configure(planner.project, entity=value, raise_on_error=False)
    assert not result.ok and result.error.startswith("1457_SYSTEM_STATE_FIELD_UNAVAILABLE:")
    assert planner.project.to_dict() == original
    valid = deepcopy(value)
    valid["name"] = "pointing-state"
    valid["data"]["state_conditions"][0]["expression"].update(field="el_deg", unit="deg")
    saved = planner.configure(planner.project, entity=valid)
    assert saved.data["state_conditions"] == valid["data"]["state_conditions"]
    assert "simulate" not in planner.metrics.snapshot()
