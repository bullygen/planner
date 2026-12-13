"""Общий порядок и предпочтения проверяются по реальным антенным исполнениям."""

import math
from copy import deepcopy

import pytest
from tests.planner.antenna.system_program_cases import observing_system

from tests.planner.experiment.coordinated_cases import coordinated_system
from planner.runtime.system.programs import compile_system_program
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.programs import model_programs


def order(before, after, *, soft=False, **gap):
    expression = {"kind": "precedence", "before": before, "after": after, **gap}
    if soft:
        expression["unsatisfied_suitability"] = 0.25
    return {
        "name": "order",
        "kind": "soft" if soft else "hard",
        "expression": expression,
        "units": {"suitability": "1"} if soft else {},
    }


def preference(goal, source, *, suitability=False):
    expression = {"kind": "suitability" if suitability else "formula", "goal_ids": [goal], "source": source}
    if not suitability:
        expression["unsatisfied_suitability"] = 0.25
    return {"name": "preferred", "kind": "soft", "expression": expression, "units": {"suitability": "1"}}


def test_single_model_uses_same_physical_gap_contract_as_direct_api():
    planner, physical, original = observing_system()
    before = physical.to_dict()
    value = deepcopy(original.data)
    value["constraints"] = [order("common-first", "common-second", min_gap_s=30.0, max_gap_s=30.0)]
    for observation in value["observations"]:
        observation["predicates"] = {"urgency": ["order"]}
    result = planner.run_task(
        system_product("ordered", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    first, second = [
        next(action for action in result.schedule.actions if action.goal_id == name)
        for name in ("common-first", "common-second")
    ]
    assert second.start_s - (first.start_s + first.duration_s) == 30.0
    assert physical.to_dict() == before


def test_precedence_between_independent_models_is_checked_only_where_both_goals_exist():
    planner, original = coordinated_system(shared=False)
    value = deepcopy(original.data)
    first, second = value["observations"]
    first["window_s"] = [120.0, 145.0]
    second["window_s"] = [120.0, 175.0]
    for row in value["observations"]:
        row["predicates"] = {"urgency": ["order"]}
    value["constraints"] = [order(first["id"], second["id"], min_gap_s=5.0, max_gap_s=5.0)]
    system = system_product("across-models", value)
    program = compile_system_program(planner, bind_system(planner, system))
    for native, _ in model_programs(program.scenario).values():
        assert not native.scenario.config.get("constraints")
        assert all(goal.parameters["predicates"]["urgency"] == [] for goal in native.goals.get_items())
    result = planner.evaluate(program, repair_limit=0)
    assert result.feasible and result.twin.success
    starts = {action.goal_id: action.start_s for action in result.schedule.actions}
    assert starts[second["id"]] - starts[first["id"]] == 25.0
    assert result.schedule.diagnostics["precedence_constraints"]["snapshot_rule_count"] == 1


def test_shared_preference_is_not_counted_twice_for_two_models():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    value["constraints"] = [preference("joint-first", "start < 100")]
    value["objectives"].append(
        {
            "name": "preferences",
            "source": "planning",
            "metric": "negative_log_suitability",
            "direction": "min",
            "unit": "1",
        }
    )
    result = planner.run_task(
        system_product("once", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert result.objectives["preferences"] == pytest.approx(-math.log(0.25))
    assert result.schedule.diagnostics["soft_constraints"]["rules"][0]["evaluated_count"] == 1


def test_unsatisfied_cross_model_soft_order_remains_physically_legal():
    planner, original = coordinated_system(shared=False)
    value = deepcopy(original.data)
    first, second = value["observations"]
    value["constraints"] = [order(first["id"], second["id"], soft=True, min_gap_s=5.0)]
    result = planner.run_task(
        system_product("soft-order", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert {action.start_s for action in result.schedule.actions} == {120.0}
    assert result.schedule.diagnostics["soft_constraints"]["negative_log_suitability"] == pytest.approx(
        -math.log(0.25)
    )


def test_native_common_search_prefers_the_only_maximum_of_two_legal_starts():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    value["observations"][0]["window_s"] = [120.0, 145.0]
    value["constraints"] = [preference("joint-first", "exp(-abs(start - 125))", suitability=True)]
    result = planner.run_task(
        system_product("suitability", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert (
        next(action.start_s for action in result.schedule.actions if action.goal_id == "joint-first") == 125.0
    )
    assert result.schedule.diagnostics["soft_constraints"]["negative_log_suitability"] == 0.0


@pytest.mark.parametrize("after_optional", [True, False])
def test_off_grid_optional_predecessor_cannot_be_skipped_while_after_is_executed(after_optional):
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    value["observations"][0].update(window_s=[120.1, 140.1], optional=True)
    value["observations"][1]["optional"] = after_optional
    value["constraints"] = [order("joint-first", "joint-second")]
    result = planner.run_task(
        system_product("missing-predecessor", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible is after_optional
    if after_optional:
        assert result.twin.success and not result.twin.executed_actions
    else:
        assert not result.objectives and result.science is None


@pytest.mark.parametrize("damage", ["id", "gap", "scope", "parameter", "unit"])
def test_bad_rules_are_rejected_before_compilation_or_physics(damage):
    _, _, original = observing_system()
    value = deepcopy(original.data)
    rule = order("common-first", "common-second")
    if damage == "id":
        rule["expression"]["before"] = "missing"
    elif damage == "gap":
        rule["expression"].update(min_gap_s=3.0, max_gap_s=2.0)
    elif damage == "scope":
        rule = preference("missing", "True")
    elif damage == "parameter":
        rule = preference("common-first", 'parameters["energy"] > 0')
    else:
        rule = preference("common-first", "True")
        rule["units"]["suitability"] = "s"
    value["constraints"] = [rule]
    with pytest.raises(PlannerError):
        system_product("invalid-condition", value)


def test_repeated_observation_previews_the_same_suitability_as_the_template():
    from planner.authoring import preview_reschedule

    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value['constraints'] = [preference('common-first','1 / (1 + abs(start - 60))',suitability=True)]
    value['observations'][0]['predicates'] = {'science':['preferred']}
    world = system_product('preferred', value)
    plan = planner.run_task(world,task='evaluate_experiment_system',repair_limit=0).schedule
    slot = dict(action_id='repeat',insert={'goal_id':'common-first'},patch=dict(start_s=65.))
    preview = preview_reschedule(plan,program=world,action_id='repeat',changes=[slot])
    assert next(t['suitability'] for t in preview['starts'] if t['start_s']==65.) == pytest.approx(1/6)
