"""Условия задаются один раз и исполняются теми же L2/L3 у всех участников."""

from copy import deepcopy

import pytest
from tests.fixtures.observing_system import observing_system
from tests.planner.spacecraft.system_program_cases import spacecraft_observing_system

from tests.fixtures.coordinated_cases import coordinated_system
from planner.runtime.system.programs import compile_system_program
from planner.domain.mission.program_origin import validate_program_origin
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.programs import model_programs


def formula(name, source, ids):
    return {
        "name": name,
        "kind": "hard",
        "expression": {"kind": "formula", "source": source, "goal_ids": ids},
    }


@pytest.mark.parametrize("factory", [observing_system, spacecraft_observing_system])
def test_native_program_receives_priority_groups_and_formula_without_changing_physics(factory):
    planner, physical, original = factory()
    value = deepcopy(original.data)
    observation = value["observations"][0]
    observation.update(priority=7.0, optional=True, predicates={"env": ["allowed-start"]})
    value["constraints"] = [formula("allowed-start", "start >= 0", [observation["id"]])]
    before = physical.to_dict()
    program = compile_system_program(planner, bind_system(planner, system_product("conditions", value)))
    goal = program.goals.get(observation["id"])
    assert goal.priority == 7.0 and goal.optional
    assert goal.parameters["predicates"] == {"env": ["allowed-start"]}
    assert program.snapshot.config["constraints"] == value["constraints"]
    assert physical.to_dict() == before
    validate_program_origin(program)


def test_conditions_are_projected_only_to_models_owning_the_requested_observation():
    planner, original = coordinated_system(shared=False)
    value = deepcopy(original.data)
    identity = value["observations"][0]["id"]
    value["constraints"] = [formula("first-only", "start >= 120", [identity])]
    program = compile_system_program(planner, bind_system(planner, system_product("scoped", value)))
    native = model_programs(program.snapshot)
    for intent, mapping in native.values():
        assert bool(intent.snapshot.config.get("constraints")) == (identity in mapping)
    assert program.snapshot.config["constraints"] == value["constraints"]


@pytest.mark.parametrize(
    "case", ["unknown_goal", "unknown_rule", "wrong_scope", "bad_expression", "model_parameters"]
)
def test_invalid_conditions_are_rejected_before_any_model_is_run(case):
    _, _, original = observing_system()
    value = deepcopy(original.data)
    value["constraints"] = [formula("rule", "start >= 0", ["common-first"])]
    value["observations"][0]["predicates"] = {"env": ["rule"]}
    if case == "unknown_goal":
        value["constraints"][0]["expression"]["goal_ids"] = ["absent"]
    elif case == "unknown_rule":
        value["observations"][0]["predicates"]["env"] = ["absent"]
    elif case == "wrong_scope":
        value["constraints"][0]["expression"]["goal_ids"] = ["common-second"]
    elif case == "model_parameters":
        value["constraints"][0]["expression"]["source"] = 'True or parameters["missing"] > 0'
    else:
        value["constraints"][0]["expression"]["source"] = "start >"
    code = '0226_CONSTRAINT_INVALID|1419_SYSTEM_PREDICATE_SCOPE|0433_EXPRESSION_INVALID|1376_SYSTEM_CONSTRAINT_CONTEXT'
    with pytest.raises(PlannerError, match=code):
        system_product("invalid", value)


def test_editing_a_prepared_formula_requires_recompilation():
    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["constraints"] = [formula("rule", "start >= 0", ["common-first"])]
    program = compile_system_program(planner, bind_system(planner, system_product("rule", value)))
    program.snapshot.config["constraints"][0]["expression"]["source"] = "start >= 100"
    with pytest.raises(PlannerError, match="SYSTEM_PROGRAM_CONSTRAINTS_CHANGED"):
        validate_program_origin(program)


def test_existing_constraintspec_api_controls_the_single_model_schedule():
    from planner.domain import ConstraintSpec
    from planner.plugins.experiment.composition import compose_experiment

    planner, _, original = observing_system()
    arguments = {key: deepcopy(value) for key, value in original.data.items() if key != "schema_version"}
    condition = ConstraintSpec(
        name="late-first",
        kind="hard",
        expression={"kind": "formula", "source": "start >= 70", "goal_ids": ["common-first"]},
    )
    system = compose_experiment("late-first", **arguments, constraints=[condition])
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    assert result.feasible and result.twin.success
    assert next(row.start_s for row in result.schedule.actions if row.goal_id == "common-first") == 70.0


def test_joint_time_condition_is_checked_before_both_physical_models():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    value["observations"][0]["window_s"] = [120.0, 150.0]
    value["constraints"] = [formula("late-first", "start >= 130", ["joint-first"])]
    result = planner.run_task(
        system_product("joint-condition", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert next(row.start_s for row in result.schedule.actions if row.goal_id == "joint-first") == 130.0
    for reference in result.twin.provenance["model_results"].values():
        native = planner.project.get_item(reference["name"])
        assert next(row.start_s for row in native.executed_actions if row.goal_id == "joint-first") == 130.0


@pytest.mark.parametrize("pair", [False, True])
def test_required_delivery_keeps_its_observation_required(pair):
    from planner.presets.tracking import delivery_order
    from tests.fixtures.observing_system import delivery_network

    planner, original = delivery_network(pair=pair)
    value = deepcopy(original.data)
    value["observations"][0]["optional"] = True
    value["transfers"] = value["transfers"][:1]
    value["constraints"] = delivery_order(value)
    program = compile_system_program(planner, bind_system(planner, system_product("delivery-needed", value)))
    assert not program.goals.get("record-signal").optional
    for intent, mapping in model_programs(program.snapshot).values():
        if "record-signal" in mapping:
            assert not intent.goals.get(mapping["record-signal"][0]).optional


def test_notebook_system_uses_the_same_form_and_refreshes_an_older_embedded_schema():
    planner, _, original = observing_system()
    assert original.provenance["input_form"] == "experiment_system"
    edited = original.to_dict()
    edited["name"] = "new-rule"
    edited["data_schema"]["properties"].pop("constraints")
    edited["data"]["constraints"] = [formula("new", "start >= 0", ["common-first"])]
    saved = planner.configure(planner.project, entity=edited)
    assert "constraints" in saved.data_schema["properties"]
    assert "constraints" not in edited["data_schema"]["properties"]
    assert saved.data["constraints"] == edited["data"]["constraints"]


def test_production_checks_release_status_before_running_a_model():
    planner, physical, original = observing_system()
    physical.snapshot.sandbox = False
    value = deepcopy(original.data)
    value["constraints"] = [formula("rule", "start >= 0", ["common-first"])]
    with pytest.raises(PlannerError, match="CONSTRAINT_UNRELEASED"):
        compile_system_program(planner, bind_system(planner, system_product("draft", value)))
    value["constraints"][0]["approval_state"] = "released"
    program = compile_system_program(planner, bind_system(planner, system_product("released", value)))
    validate_program_origin(program)


def test_models_with_different_default_priorities_need_an_explicit_common_priority():
    from dataclasses import replace

    from planner import MissionPlanner
    from planner.plugins.experiment.antenna.system_program import prepare_antenna_program

    planner, original = coordinated_system()

    def prepare(source, context):
        result = prepare_antenna_program(source, context)
        if context.input_ref == "network-b":
            for goal in result["intent"].goals.get_items():
                goal.priority = 2.0
        return result

    plugins = tuple(
        replace(
            plugin,
            system_inputs=tuple(
                replace(adapter, prepare=prepare) if adapter.name == "antenna_input" else adapter
                for adapter in plugin.system_inputs
            ),
        )
        for plugin in planner.registry.application_plugins()
    )
    planner = MissionPlanner(planner.project, plugins=plugins)
    with pytest.raises(PlannerError, match="SYSTEM_PRIORITY_REQUIRED"):
        compile_system_program(planner, bind_system(planner, original))
    value = deepcopy(original.data)
    for observation in value["observations"]:
        observation["priority"] = 5.0
    program = compile_system_program(planner, bind_system(planner, system_product("agreed", value)))
    assert {goal.priority for goal in program.goals.get_items()} == {5.0}


def test_l2_may_not_rewrite_the_original_time_condition():
    from planner.domain import ScheduleCandidate
    from planner.domain.plans.scheduling import checked_schedule_result

    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["constraints"] = [formula("rule", "start >= 0", ["common-first"])]
    program = compile_system_program(planner, bind_system(planner, system_product("rule", value)))
    result = ScheduleCandidate(name="changed", snapshot=program.snapshot.clone(), goals=program.goals.clone())
    result.snapshot.config["constraints"][0]["expression"]["source"] = "start >= 70"
    with pytest.raises(PlannerError, match="SYSTEM_PROGRAM_CONSTRAINTS_CHANGED"):
        checked_schedule_result(result, program, operation="plan")
