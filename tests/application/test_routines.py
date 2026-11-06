"""Применение процедур: метаданные, малые domains GDS и подменённый L3; без миссий."""

from types import SimpleNamespace

import pytest

from mission_planner.app.routines import default_routine_registry, validate_parameters
from mission_planner.domain import (Action, ConstraintSpec, EngineProfile, ExperimentIntent, Goals,
    MissionProject, RoutineDefinition, ScenarioSnapshot, ScheduleCandidate, TimeWindow)
from mission_planner.domain.routines import routine_allowed, validate_routine_bindings
from mission_planner.errors import PlannerError


SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
    "properties": {"duration_s": {"type": "number", "exclusiveMinimum": 0},
                   "action_parameters": {"type": "object"}, "resources": {"type": "array", "items": {"type": "string"}}},
    "required": ["duration_s"], "additionalProperties": False}


def fixture(scenario="antennaarray"):
    """Никакой генерации каталога, эфемерид или SOAP sandbox."""
    antenna = scenario == "antennaarray"
    profile = EngineProfile(name="profile", twin="antenna" if antenna else "soap",
        observation="eop" if antenna else "single_dish", science="fisher" if antenna else "single_dish_completion")
    snapshot = ScenarioSnapshot(frame="ICRF", name="snapshot", scenario=scenario, epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=profile, config={"sources": [
            {"source_id": "target", "ra_rad": 0., "dec_rad": 0., "frame": "ICRF"}],
            "stations": [{"station_id": "station", "initial_state": {"az_deg": 0., "el_deg": 30.}}],
            "scan_duration_range_s": [1., 10.]})
    intent = ExperimentIntent(name="intent", scenario=snapshot, goals=Goals(name="goals"))
    routine = RoutineDefinition(name="routine", kind="science_scan" if antenna else "engineering_hold",
        compiler_id="antenna_scan" if antenna else "soap_action", scenarios=[scenario], parameters_schema=SCHEMA,
        nominal_duration_model="explicit_duration_s", resource_effect_model="station_occupancy" if antenna else "spacecraft_resources",
        state_effect_model="antenna_drive_v3" if antenna else "soap_attitude",
        simulator_action="antenna_track" if antenna else "stop", science_hook="eop" if antenna else None,
        effects={"resources": ["station" if antenna else "spacecraft"]})
    engines = SimpleNamespace(resolve=lambda kind, context: SimpleNamespace(spec=SimpleNamespace(
        plugin_id=getattr(context.profile, kind), capabilities={"routine_conditions": True})))
    return intent, routine, engines


def instantiate(intent, definition, engines, *, constraints=None, parameters=None):
    """Штатный factory интерфейс без диспетчера и внешних исполнений."""
    return default_routine_registry().instantiate(definition, intent, name="created", target_id="target",
        windows=[TimeWindow(name="window", start_s=0., end_s=10.).to_dict()], priority=1., optional=False,
        parameters={"duration_s": 2.} if parameters is None else parameters,
        constraints=constraints or {}, engines=engines)


def test_schema_standard_keywords_and_no_external_references():
    validate_parameters(SCHEMA, {"duration_s": 2.})
    for value in ({"duration_s": True}, {"duration_s": float("nan")}, {"duration_s": 2., "unknown": 1}):
        with pytest.raises(PlannerError, match="ROUTINE_PARAMETERS_INVALID"):
            validate_parameters(SCHEMA, value)
    with pytest.raises(PlannerError, match="ROUTINE_SCHEMA_EXTERNAL_REF"):
        validate_parameters({**SCHEMA, "$ref": "file:///etc/passwd"}, {})
    nested = {**SCHEMA, "$defs": {"seconds": {"type": "number", "minimum": 1}},
              "properties": {"duration_s": {"$ref": "#/$defs/seconds"}}}
    with pytest.raises(PlannerError, match="ROUTINE_PARAMETERS_INVALID"):
        validate_parameters(nested, {"duration_s": .5})


@pytest.mark.parametrize("scenario", ["antennaarray", "spacecraft", "svlbi"])
def test_instantiation_is_a_new_snapshot_and_uses_explicit_models(scenario):
    intent, definition, engines = fixture(scenario)
    original = intent.to_dict()
    result = instantiate(intent, definition, engines)
    assert intent.to_dict() == original
    goal = result.goals.get("created")
    assert goal.duration_s == 2. and goal.provenance["routine"]["definition_hash"]
    assert result.scenario.name != intent.scenario.name
    validate_routine_bindings(result)
    validate_routine_bindings(ExperimentIntent.from_dict(result.to_dict()))
    if scenario != "antennaarray":
        assert goal.parameters["soap"] == {"kind": "stop"}
        assert goal.parameters["produces_observations"] is False


@pytest.mark.parametrize("field,value,code", [
    ("nominal_duration_model", "invented", "ROUTINE_MODEL_UNSUPPORTED"),
    ("compiler_id", "import.any.module", "ROUTINE_COMPILER_UNAVAILABLE"),
    ("scenarios", ["spacecraft"], "ROUTINE_SCENARIO_MISMATCH"),
    ("science_hook", "image", "ROUTINE_ADAPTER_MISMATCH")])
def test_unknown_models_and_scenario_mismatch_are_rejected(field, value, code):
    intent, definition, engines = fixture()
    setattr(definition, field, value)
    with pytest.raises(PlannerError, match=code):
        instantiate(intent, definition, engines)


def test_abort_is_bound_and_cannot_be_deleted():
    intent, definition, engines = fixture()
    definition.abort_conditions = ["abort"]
    rule = ConstraintSpec(name="abort", kind="hard", expression={"kind": "formula", "source": "True"})
    created = instantiate(intent, definition, engines, constraints={"abort": rule})
    validate_routine_bindings(created)
    created.goals.get("created").parameters["routine_abort_conditions"] = []
    with pytest.raises(PlannerError, match="ROUTINE_RECOMPILE_REQUIRED"):
        validate_routine_bindings(created)


def conditioned_intent():
    """Старт ≤8 с, длительность 2 с: занятый слот 9 не должен запрещать старт 8."""
    intent, definition, engines = fixture()
    definition.preconditions = ["start-bound"]
    condition = ConstraintSpec(name="start-bound", kind="hard", expression={"kind": "formula", "source": "start <= 8"}, units={"start": "s"})
    return instantiate(intent, definition, engines, constraints={condition.name: condition})


def test_preconditions_guard_actual_start_and_duration_in_common_checker():
    from mission_planner.plugins.scheduler.checker import check_schedule
    intent = conditioned_intent()
    goal = intent.goals.get("created")
    assert routine_allowed(goal, 8.) and not routine_allowed(goal, 9.)
    plan = ScheduleCandidate(name="plan", scenario=intent.scenario.clone(), goals=intent.goals.clone(),
        actions=[Action(name="created", goal_id="created", kind=goal.kind, target_id=goal.target_id,
                        start_s=9., duration_s=1., resources=goal.resources, parameters=goal.parameters)])
    checked = check_schedule(plan)
    assert "ROUTINE_PRECONDITION" in {v.code for v in checked.violations}
    intent.scenario.config["routine_definitions"]["routine"]["version"] = "changed"
    with pytest.raises(PlannerError, match="ROUTINE_RECOMPILE_REQUIRED"):
        validate_routine_bindings(intent)


def test_precondition_units_are_converted_and_missing_unit_rejected():
    intent = conditioned_intent()
    goal = intent.goals.get("created")
    condition = goal.parameters["routine_preconditions"][0]
    condition["expression"]["source"] = "duration >= 1"
    condition["units"] = {"duration": "min"}
    assert not routine_allowed(goal, 0., duration_s=2.)
    assert routine_allowed(goal, 0., duration_s=60.)
    condition["units"] = {}
    with pytest.raises(PlannerError, match="UNIT_MISSING"):
        routine_allowed(goal, 0.)


def test_gds_domain_checks_placement_not_every_occupied_slot():
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    problem, _ = GdsScheduler(physical_checks=False).compile(conditioned_intent())
    compiled = problem.compile()
    assert any(p.start == 8 for p in compiled.domains[0])


def test_duration_guard_does_not_mutate_cached_physical_answer():
    import gds
    from mission_planner.plugins.scheduler.routine_callbacks import duration_guard
    intent = conditioned_intent()
    answer = gds.DurationResult(); answer.status = gds.DurationStatus.FEASIBLE; answer.seconds = 2.
    guarded = duration_guard(lambda request: answer, intent.goals.get_items(), intent.scenario)
    request = gds.DurationRequest(); request.after = 0; request.start_seconds = 9.
    assert guarded(request).status == gds.DurationStatus.INFEASIBLE
    assert answer.status == gds.DurationStatus.FEASIBLE
    request.start_seconds = 8.
    assert guarded(request).status == gds.DurationStatus.FEASIBLE


def routine_block():
    """Одна структурно проверенная цель; физическая модель не запускается."""
    from copy import deepcopy
    from mission_planner.domain import BlockContract
    from mission_planner.domain.hierarchy import configuration_hash
    from mission_planner.domain.plans import freeze_selection
    from mission_planner.plugins.scheduler.checker import check_schedule
    intent = conditioned_intent()
    intent.scenario.horizon_s = 20.
    unused = deepcopy(intent.scenario.config["routine_definitions"]["routine"])
    unused["name"] = "unused"
    intent.scenario.config["routine_definitions"]["unused"] = unused
    goal = intent.goals.get("created")
    source = check_schedule(ScheduleCandidate(name="source", scenario=intent.scenario, goals=intent.goals,
        actions=[Action(name="activity", goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
            start_s=0., duration_s=2., resources=goal.resources, parameters=goal.parameters)]))
    assert source.status == "FEASIBLE", source.violations
    contract = BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.scenario)])
    block = freeze_selection(source, ["activity"], name="block", contract=contract)
    scenario = source.scenario.clone()
    scenario.config.pop("routine_definitions")
    destination = ScheduleCandidate(name="destination", scenario=scenario, goals=Goals(name="empty"))
    return source, block, destination


def test_block_carries_only_used_definitions_through_roundtrip_and_move():
    from mission_planner.domain import PlanNode
    from mission_planner.domain.plans import insert_block, move_block
    from mission_planner.plugins.scheduler.checker import check_schedule
    source, block, target = routine_block()
    before = source.to_dict(), block.to_dict(), target.to_dict()
    block = PlanNode.from_dict(block.to_dict())
    placed = insert_block(target, block, 4., {}, name="placed")
    assert set(block.routine_definitions) == {"routine"}
    assert set(placed.scenario.config["routine_definitions"]) == {"routine"}
    assert placed.status == "DRAFT" and placed.checked_hash is None
    checked = check_schedule(placed)
    assert checked.status == "FEASIBLE", checked.violations
    moved = move_block(checked, "block", 9., {}, name="moved")
    assert "ROUTINE_PRECONDITION" in {v.code for v in check_schedule(moved).violations}
    assert (source.to_dict(), block.to_dict(), target.to_dict()) == before


def test_nested_reference_block_carries_definition_and_rejects_conflicting_version():
    from copy import deepcopy
    from mission_planner.domain import PlanNode
    from mission_planner.domain.hierarchy import reference_node
    from mission_planner.domain.plans import insert_block
    _, block, target = routine_block()
    reference = reference_node(block, name="reference")
    parent = PlanNode(name="session", level="session", children=[reference])
    placed = insert_block(target, parent, 4., {}, name="placed", recheck=True)
    validate_routine_bindings(placed)
    assert placed.goals.get("session:created").provenance["routine"] == block.goals.get("created").provenance["routine"]
    parent.routine_definitions = deepcopy(block.routine_definitions)
    parent.routine_definitions["routine"]["version"] = "different"
    with pytest.raises(PlannerError, match="ROUTINE_VERSION_CONFLICT"):
        insert_block(target, parent, 4., {}, name="bad", recheck=True)


def test_block_conflict_never_overwrites_destination_definition():
    from copy import deepcopy
    from mission_planner.domain.plans import insert_block
    _, block, target = routine_block()
    target.scenario.config["routine_definitions"] = deepcopy(block.routine_definitions)
    target.scenario.config["routine_definitions"]["routine"]["version"] = "another"
    before = target.to_dict()
    with pytest.raises(PlannerError, match="ROUTINE_VERSION_CONFLICT"):
        insert_block(target, block, 4., {}, name="bad")
    assert target.to_dict() == before


@pytest.mark.parametrize("tamper", ["missing", "changed"])
def test_block_definition_is_part_of_immutable_content(tamper):
    from mission_planner.domain.plans import insert_block
    _, block, target = routine_block()
    if tamper == "missing":
        block.routine_definitions = {}
    else:
        block.routine_definitions["routine"]["version"] = "changed"
    with pytest.raises(PlannerError, match="FROZEN_BLOCK_CHANGED"):
        insert_block(target, block, 4., {}, name="bad")


def test_editable_block_cannot_silently_drop_required_definition():
    from mission_planner.domain.hierarchy import fork_node
    from mission_planner.domain.plans import insert_block
    _, block, target = routine_block()
    changed = fork_node(block, name="fork")
    changed.routine_definitions = {}
    with pytest.raises(PlannerError, match="ROUTINE_RECOMPILE_REQUIRED"):
        insert_block(target, changed, 4., {}, name="bad", recheck=True)


@pytest.mark.parametrize("tamper", [None, "binding", "conditions"])
def test_explicit_goal_mapping_preserves_routine_contract(tamper):
    from mission_planner.domain.plans import insert_block
    _, block, target = routine_block()
    goal = block.goals.get("created").clone(); goal.name = "existing"
    if tamper == "binding":
        goal.provenance = {}
    elif tamper == "conditions":
        goal.parameters["routine_preconditions"] = []
    target.goals.add(goal)
    if tamper:
        with pytest.raises(PlannerError, match="BLOCK_ROUTINE_MISMATCH"):
            insert_block(target, block, 4., {}, name="bad", goal_mapping={"created": "existing"})
    else:
        placed = insert_block(target, block, 4., {}, name="placed", goal_mapping={"created": "existing"})
        validate_routine_bindings(placed)
        assert placed.actions[0].goal_id == "existing" and len(placed.goals.get_items()) == 1


def test_bound_preconditions_and_execution_context_cannot_be_replaced():
    intent = conditioned_intent()
    intent.scenario.profile.outer = "another-search"
    intent.scenario.profile.scheduler = "another-scheduler"
    validate_routine_bindings(intent)
    changed = intent.clone()
    changed.goals.get("created").parameters["routine_preconditions"] = []
    with pytest.raises(PlannerError, match="ROUTINE_RECOMPILE_REQUIRED"):
        validate_routine_bindings(changed)
    intent.scenario.profile.twin = "another-twin"
    with pytest.raises(PlannerError, match="ROUTINE_RECOMPILE_REQUIRED"):
        validate_routine_bindings(intent)


def test_public_operation_keeps_library_and_original_task():
    from mission_planner.app.manipulator import MissionPlanner
    project = MissionProject(name="project")
    intent, definition, _ = fixture()
    project.add_item(intent); project.add_item(definition)
    planner = MissionPlanner(project)
    result = planner.instantiate_routine(project.get_item(intent.name), routine_name=definition.name,
        goal_name="created", target_id="target", parameters={"duration_s": 2.},
        windows=[TimeWindow(name="w", start_s=0., end_s=10.).to_dict()])
    assert len(result.goals.get_items()) == 1 and not project.get_item(intent.name).goals.get_items()
    assert planner.get_catalogue()["routine_compilers"]


def test_created_science_procedure_uses_same_msb_l2_l3_l4_pipeline():
    """L2/L3 — детерминированные fixtures; L4 — штатный SD exposure evaluator."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.registry import engine_spec
    from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult
    from mission_planner.plugins.scheduler.checker import check_schedule

    class FixtureScheduler:
        SCENARIOS = ("spacecraft",)
        def __init__(self):
            self.spec = engine_spec(type(self), "scheduler", "fixture")
        def check(self, plan, *, twin, revalidate_block_configuration=False):
            return check_schedule(plan)
        def repair(self, plan, feedback):
            raise NotImplementedError('Fixture проверяет создание процедуры, не ремонт')
        def plan(self, intent):
            goal = intent.goals.get("created")
            action = Action(name="created", goal_id=goal.name, target_id=goal.target_id,
                kind=goal.kind, start_s=0., duration_s=goal.duration_s, resources=goal.resources,
                parameters=goal.parameters)
            return check_schedule(ScheduleCandidate(name="fixture-plan", scenario=intent.scenario.clone(),
                goals=intent.goals.clone(), actions=[action]))

    class FixtureTwin:
        SCENARIOS = ("spacecraft",)
        def __init__(self):
            self.spec = engine_spec(type(self), "twin", "soap")
        def simulate_nominal(self, plan, seed):
            assert plan.actions[0].parameters["soap"]["kind"] == "stop"
            return TwinRunResult(name="fixture-execution", schedule=plan.clone(), success=True,
                executed_actions=[a.clone() for a in plan.actions], feedback=DynamicConstraintFeedback(name="feedback"),
                applicability=["fixture; native SOAP was not run"])

    project = MissionProject(name="pipeline")
    intent, definition, _ = fixture("spacecraft")
    intent.scenario.profile.scheduler = "fixture"
    definition.kind = "point"; definition.science_hook = "single_dish"
    project.add_item(intent); project.add_item(definition)
    planner = MissionPlanner(project)
    planner.registry.register(FixtureScheduler())
    planner.registry.engines["twin", "soap"] = FixtureTwin()
    created = planner.instantiate_routine(project.get_item(intent.name), routine_name=definition.name,
        goal_name="created", target_id="target", parameters={"duration_s": 2.},
        windows=[TimeWindow(name="w", start_s=0., end_s=10.).to_dict()])
    result = planner.pipeline({
        "schedule": {"operation": "schedule", "obj": created},
        "execution": {"operation": "simulate", "obj": "@schedule"},
        "data": {"operation": "synthesize", "obj": "@execution"},
        "science": {"operation": "infer", "obj": "@data"},
    })
    assert not result.failed
    science = result.output
    assert science.metrics["science_completion"] == 1.
    assert science.metric_units["science_completion"] == "1"


def test_routine_instantiation_is_queued_under_worker_budget(tmp_path):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.storage.local_project_store import ProjectStore
    from mission_planner.app.worker import run_worker
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("operator", "routine-test-password", "admin", bootstrap=True)
    store = ProjectStore(tmp_path)
    project = store.create("routines")
    intent, definition, _ = fixture()
    project.add_item(intent); project.add_item(definition); store.save(project.name, project)
    with TestClient(app) as client:
        response = client.post("/api/session/login", json={"username": "operator", "password": "routine-test-password"})
        client.headers["x-csrf-token"] = response.json()["csrf_token"]
        response = client.post("/api/projects/routines/operations/instantiate_routine", json={
            "object_name": intent.name, "fingerprint": project.fingerprint(), "attributes": {
                "routine_name": definition.name, "goal_name": "created", "target_id": "target",
                "parameters": {"duration_s": 2.}, "windows": [{"name": "w", "start_s": 0., "end_s": 10.}]}})
        assert response.status_code == 200, response.text
        job = response.json()["job"]
        assert job["status"] == "QUEUED"
        run_worker(tmp_path, once=True, job_id=job["id"])
        status = next(row for row in client.get("/api/jobs").json() if row["id"] == job["id"])
        assert status["status"] == "COMPLETE", status
    assert not store.open("routines").get_item(intent.name).goals.get_items()
