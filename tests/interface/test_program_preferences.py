"""Форма условий сохраняет одни ConstraintSpec, включая вложенное переключение вида."""

import json
import subprocess
from copy import deepcopy

from antenna.system_program_cases import observing_system

from mission_planner.plugins.experiment.conditions import condition_schema
from mission_planner.plugins.experiment.experiment_system import system_product


def test_switching_requirement_and_expression_keeps_only_applicable_fields(tmp_path):
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(condition_schema()))
    result = subprocess.run(
        ["node", "tests/interface/program_preferences_ui.js", str(path)],
        check=True,
        text=True,
        capture_output=True,
    )
    variants = json.loads(result.stdout)
    planner, _, original = observing_system()
    for index, rule in enumerate(variants):
        value = deepcopy(original.data)
        value["constraints"] = [rule]
        saved = planner.configure(
            planner.project, entity=system_product("rule-" + str(index), value).to_dict()
        )
        assert saved.data["constraints"] == [rule]


def test_conditional_reference_is_checked_at_the_selected_nested_branch():
    planner, _, original = observing_system()
    value = original.to_dict()
    value["name"] = "invalid-order"
    value["data"]["constraints"] = [
        {
            "name": "order",
            "kind": "soft",
            "units": {"suitability": "1"},
            "expression": {
                "kind": "precedence",
                "before": "missing",
                "after": "common-second",
                "unsatisfied_suitability": 0.25,
            },
        }
    ]
    before = planner.project.to_dict()
    response = planner.configure(planner.project, entity=value, raise_on_error=False)
    assert not response.ok and response.error.startswith("INPUT_FORM_REFERENCE_INVALID:")
    assert planner.project.to_dict() == before
