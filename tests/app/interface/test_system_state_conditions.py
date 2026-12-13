"""Форма предлагает только доступные для модели состояния и единицы."""

import json
import subprocess

from tests.fixtures.observing_system import observing_system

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
