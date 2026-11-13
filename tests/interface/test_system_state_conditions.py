"""Каталоги состояния используются одинаково формой и проверкой сохранённого опыта."""

import json
import subprocess
from copy import deepcopy

from antenna.system_program_cases import observing_system

from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.state_conditions import state_condition_schema


def test_state_selectors_read_only_declared_objects_sources_and_units(tmp_path):
    planner, physical, system = observing_system()
    description = planner.run_task(physical, task="inspect_system_input")
    value = system.to_dict()
    value["data"]["state_conditions"] = [
        {
            "name": "pointing",
            "component_id": "antenna-0",
            "state_source": "antenna_station",
            "goal_ids": ["common-first"],
            "phase": "precondition",
            "expression": {"kind": "threshold"},
        }
    ]
    path = tmp_path / "states.json"
    path.write_text(
        json.dumps(
            {
                "value": value,
                "project": planner.project.to_dict(),
                "description": description,
                "schema": state_condition_schema(),
            }
        )
    )
    subprocess.run(["node", "tests/interface/system_state_choices_ui.js", str(path)], check=True)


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
    assert not result.ok and result.error.startswith("SYSTEM_STATE_FIELD_UNAVAILABLE:")
    assert planner.project.to_dict() == original
    valid = deepcopy(value)
    valid["name"] = "pointing-state"
    valid["data"]["state_conditions"][0]["expression"].update(field="el_deg", unit="deg")
    saved = planner.configure(planner.project, entity=valid)
    assert saved.data["state_conditions"] == valid["data"]["state_conditions"]
    assert "simulate" not in planner.metrics.snapshot()


def test_state_summary_uses_saved_samples_and_preserves_missing_evidence(tmp_path):
    from experiment.test_system_state_conditions import condition

    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"], unit="rad")]
    result = planner.run_task(
        system_product("summary", value), task="evaluate_experiment_system", repair_limit=0
    )
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps(result.to_dict()))
    subprocess.run(["node", "tests/interface/system_state_summary_ui.js", str(path)], check=True)
