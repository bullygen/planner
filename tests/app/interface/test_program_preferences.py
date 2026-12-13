"""Форма условий сохраняет одни ConstraintSpec, включая вложенное переключение вида."""

import json
import subprocess
from copy import deepcopy

from tests.app.antenna.system_program_cases import observing_system

from planner.plugins.experiment.forms.conditions import condition_schema
from planner.plugins.experiment.experiment_system import system_product


def test_switching_requirement_and_expression_keeps_only_applicable_fields(tmp_path):
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(condition_schema()))
    result = subprocess.run(
        ["node", 'tests/app/interface/program_preferences_ui.js', str(path)],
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
