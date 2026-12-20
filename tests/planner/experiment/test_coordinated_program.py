"""Один поиск времени, реальные L3, синхронность и независимое наложение программ."""

from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from tests.fixtures.coordinated_cases import coordinated_system
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product


def compile_program(planner, system):
    bound = planner.run_task(system, task="bind_experiment_system")
    return planner.run_task(bound, task="compile_experiment_system")


@pytest.mark.parametrize('instrumented', [True, False])
def test_shared_observations_use_one_gds_and_both_model_histories(monkeypatch, instrumented):
    from functools import wraps

    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    planner, system = coordinated_system()

    def independent_plan(*args, **kwargs):
        raise AssertionError("Independent L2 plans must not be combined")

    monkeypatch.setattr(GdsScheduler, "plan", independent_plan)
    native_calls = []
    original = AntennaTwin.simulate_nominal
    if not instrumented:
        original = original.__wrapped__

    @wraps(original)
    def observed(self, schedule, seed=42):
        native_calls.append(schedule.name)
        return original(self, schedule, seed)

    monkeypatch.setattr(AntennaTwin, "simulate_nominal", observed)
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    assert result.feasible and result.twin.success and result.science is None
    assert result.objectives["exposure"] == 40.0
    assert planner.measurements.latest['counter_support']['l3_simulator_calls']
    assert planner.measurements.latest['l3_simulator_calls'] == len(native_calls)
    assert result.schedule.diagnostics["gds_counters"]["compiled_problems"] == 1
    assert {a.goal_id for a in result.twin.executed_actions} == {"joint-first", "joint-second"}
    receipts = result.twin.provenance["model_results"]
    assert set(receipts) == {"network-a", "network-b"}
    timings = []
    for reference in receipts.values():
        native = planner.project.get_item(reference["name"])
        timings.append([(a.goal_id, a.start_s, a.duration_s) for a in native.executed_actions])
        trace = [row for row in native.telemetry if row.get("station_id") == "synthetic-0"]
        assert len(trace) == 2
        assert trace[1]["entry_state"]["ready_s"] == trace[0]["end_s"]
    assert timings[0] == timings[1] == [("joint-first", 120.0, 20.0), ("joint-second", 155.0, 20.0)]


def test_disjoint_observations_can_run_at_the_same_time():
    planner, system = coordinated_system(shared=False)
    # При вычитании 20,2 из 140,2 получается значение чуть меньше 120.
    value = deepcopy(system.data)
    value['observations'][0].update(window_s=[120., 140.2], duration_s=20.2)
    system = system_product('fractional', value)
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    assert result.feasible and result.twin.success
    assert [action.start_s for action in result.schedule.actions] == [120.0, 120.0]
    assert not set(result.schedule.actions[0].resources) & set(result.schedule.actions[1].resources)


@pytest.mark.parametrize('difference', ['short', 'long', 'target'])
def test_changed_execution_does_not_confirm_requested_common_observation(monkeypatch, difference):
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    planner,system=coordinated_system()
    original=AntennaTwin.simulate_nominal
    def altered(self,schedule,seed=42):
        value=original(self,schedule,seed)
        if difference=='target': value.executed_actions[0].target_id='different'
        else: value.executed_actions[0].duration_s+=(-1. if difference=='short' else 1.)
        return value
    monkeypatch.setattr(AntennaTwin,'simulate_nominal',altered)
    with pytest.raises(HandlerError,match='SYSTEM_MODEL_UNCONFIRMED'):
        planner.run_task(system,task='evaluate_experiment_system',repair_limit=0)


def test_model_failure_is_preserved_and_not_reported_as_impossibility():
    planner, system = coordinated_system()
    source = planner.project.get_item("network-b")
    source.snapshot.config["stations"][0]["available"] = False
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    assert not result.feasible and result.twin is None
    assert result.schedule.status == "TIMEOUT"
    reasons = result.schedule.diagnostics["last_candidate_violations"]
    assert any(
        row["code"] == "1322_STATION_UNAVAILABLE" and "model:network-b" in row["causal_tags"] for row in reasons
    )
    assert any("joint-first" in row["activity_ids"] for row in reasons)


@pytest.mark.parametrize(
    "failure,code",
    [
        ("grid", "1429_SYSTEM_PROGRAM_GRID_MISMATCH"),
        ("science", "1408_SYSTEM_JOINT_SCIENCE_REQUIRED"),
        ("catalogue", "1368_SYSTEM_BINDING_IDENTITY_CONFLICT"),
    ],
)
def test_incompatible_inputs_are_rejected_before_search(failure, code):
    planner, system = coordinated_system()
    source = planner.project.get_item("network-b")
    if failure == "grid":
        source.snapshot.time_quantum_s = 1.0
    elif failure == "science":
        source.snapshot.profile.observation = "eop"
    else:
        source.snapshot.config["sources"][0]["ra_rad"] += 0.1
    with pytest.raises(HandlerError, match=code):
        compile_program(planner, system)


def test_no_original_observations_are_run_for_idle_model():
    planner, system = coordinated_system(shared=False)
    value = deepcopy(system.data)
    value["observations"] = value["observations"][:1]
    result = planner.run_task(
        system_product("idle-network", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible
    idle = planner.project.get_item(result.twin.provenance["model_results"]["network-b"]["name"])
    assert not idle.executed_actions and not idle.telemetry
    assert set(idle.final_state) == {"synthetic-0", "synthetic-1", "synthetic-2"}


def test_modified_native_physics_needs_recompilation():
    from planner.plugins.experiment.design.programs import model_programs

    planner, system = coordinated_system()
    program = compile_program(planner, system)
    program.snapshot.config["system_programs"]["network-b"]["intent"]["snapshot"]["config"]["stations"][0][
        "max_az_speed_deg_s"
    ] = 100.0
    with pytest.raises(PlannerError, match="SYSTEM_PROGRAMS_CHANGED"):
        model_programs(program.snapshot)


def test_common_objectives_and_seed_are_applied_to_single_input():
    from tests.fixtures.observing_system import observing_system

    planner, source, system = observing_system()
    value = deepcopy(system.data)
    value["objectives"] = [
        {"name": "time", "metric": "scheduled_time_s", "source": "planning", "direction": "max", "unit": "s"}
    ]
    value["seed"] = 17
    program = compile_program(planner, system_product("common-criteria", value))
    assert program.snapshot.config["objectives"] == value["objectives"]
    assert program.seed == program.snapshot.seed == 17
    assert source.seed == 42
