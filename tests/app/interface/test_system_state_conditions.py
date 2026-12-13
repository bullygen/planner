"""Каталоги состояния используются одинаково формой и проверкой сохранённого опыта."""

import json
import subprocess
from copy import deepcopy

from tests.app.antenna.system_program_cases import observing_system

from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.forms.state_conditions import state_condition_schema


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
    subprocess.run(["node", 'tests/app/interface/system_state_choices_ui.js', str(path)], check=True)


def test_saved_state_assessment_retains_physical_units_and_ranges(tmp_path):
    from tests.app.experiment.test_system_state_conditions import condition

    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"], unit="rad")]
    result = planner.run_task(
        system_product("summary", value), task="evaluate_experiment_system", repair_limit=0
    )
    check = result.twin.provenance["condition_assessment"]["checks"][0]
    assert check["units"]["value"] == "rad"
    assert 0 < check["ranges"]["value"][0] <= check["ranges"]["value"][1] < 2
    assert check["violated"] is False
