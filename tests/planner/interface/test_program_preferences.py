"""Форма условий сохраняет одни ConstraintSpec, включая вложенное переключение вида."""

from tests.planner.antenna.system_program_cases import observing_system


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
    assert not response.ok and response.error.startswith("0508_INPUT_FORM_REFERENCE_INVALID:")
    assert planner.project.to_dict() == before
