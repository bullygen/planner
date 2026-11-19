"""Сохранённая форма и Python запускают одну постановку L1 без повторного JSON задачи."""

from copy import deepcopy

import pytest
from tests.planner.antenna.system_program_cases import observing_system

from planner.plugins.experiment.system_search_tasks import design_candidate


def saved_definition(system):
    value = system.to_dict()
    value["name"] = "search-from-form"
    value["data"]["optimization"] = {
        "variables": [
            {
                "name": "Длительность",
                "bounds": [20.0, 25.0],
                "step": 5.0,
                "targets": [{"path": ["observations", 0, "duration_s"]}],
            }
        ],
        "parameters": {"generations": 1, "population": 4},
        "repair_limit": 0,
    }
    return value


def test_saved_search_runs_without_operation_attributes_and_preserves_settings(tmp_path):
    planner, _, system = observing_system()
    planner.run_directory = tmp_path
    definition = saved_definition(system)
    before = deepcopy(definition)
    saved = planner.configure(planner.project, entity=definition)
    assert definition == before and saved.data["optimization"] == definition["data"]["optimization"]
    assert "evaluate" not in planner.metrics.snapshot()
    result = planner.run_task(saved, task="optimize_experiment_system")
    assert result.results["front"]
    assert result.provenance["system_design"]["descriptions"]["Длительность"]["unit"] == "s"
    selected = planner.run_task(result, task="select_experiment_design")
    payload = design_candidate(planner, result)
    assert selected.data["observations"][0]["duration_s"] == payload["values"]["Длительность"]
    assert "optimization" not in selected.data


@pytest.mark.parametrize(
    "damage", ["missing_path", "protected", "missing_input", "module", "parameters", "bounds", "kind"]
)
def test_invalid_saved_search_is_rejected_before_project_changes(damage):
    planner, _, system = observing_system()
    value = saved_definition(system)
    settings = value["data"]["optimization"]
    variable = settings["variables"][0]
    if damage == "missing_path":
        variable["targets"][0]["path"] = ["observations", 4, "duration_s"]
    elif damage == "protected":
        variable["targets"][0]["path"] = ["seed"]
    elif damage == "missing_input":
        variable["targets"][0]["input_ref"] = "missing"
    elif damage == "module":
        settings["engine"] = "missing"
    elif damage == "parameters":
        settings["parameters"]["population"] = 1
    elif damage == "bounds":
        variable["bounds"] = [25.0, 20.0]
    else:
        variable["kind"] = "participant"
        variable["component_id"] = "antenna-0"
    before = planner.project.to_dict()
    response = planner.configure(planner.project, entity=value, raise_on_error=False)
    assert not response.ok and response.error_type == "PlannerError"
    assert planner.project.to_dict() == before
    assert "evaluate" not in planner.metrics.snapshot()
