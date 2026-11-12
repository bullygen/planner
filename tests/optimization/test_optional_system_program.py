"""Пропуск разрешённого наблюдения проверяется реальными моделями участников."""

from copy import deepcopy

from experiment.coordinated_cases import coordinated_system

from mission_planner.app.system_programs import compile_system_program
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.system_bindings import bind_system


def test_conflicting_optional_observation_can_be_omitted():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    value["observations"][1].update(window_s=[120.0, 140.0], optional=True)
    result = planner.run_task(
        system_product("optional", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert [action.goal_id for action in result.schedule.actions] == ["joint-first"]
    assert {action.goal_id for action in result.twin.executed_actions} == {"joint-first"}


def test_common_priority_selects_the_more_valuable_optional_observation():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    for observation, priority in zip(value["observations"], (1.0, 10.0), strict=True):
        observation.update(window_s=[120.0, 140.0], optional=True, priority=priority)
    result = planner.run_task(
        system_product("priorities", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible
    assert [action.goal_id for action in result.twin.executed_actions] == ["joint-second"]


def test_optional_windows_without_grid_points_leave_a_real_idle_execution():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    for observation in value["observations"]:
        observation.update(window_s=[120.5, 140.5], optional=True)
    result = planner.run_task(
        system_product("off-grid", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    assert result.schedule.actions == []
    assert len(result.twin.provenance["model_results"]) == 2


def test_common_repair_reconstructs_the_program_with_its_name_and_conditions():
    planner, system = coordinated_system()
    program = compile_system_program(planner, bind_system(planner, system))
    plan = planner.schedule(program)
    repaired = planner.repair(plan)
    assert repaired.status == "FEASIBLE"
    assert {action.goal_id for action in repaired.actions} == {"joint-first", "joint-second"}
