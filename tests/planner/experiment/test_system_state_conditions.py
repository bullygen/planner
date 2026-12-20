"""Условия общего опыта читают состояния реального антенного L3, не константы формы."""

from copy import deepcopy

import pytest
from tests.fixtures.observing_system import observing_system

from tests.fixtures.coordinated_cases import coordinated_system
from planner.runtime.system.programs import compile_system_program
from planner.domain import ScheduleCandidate
from planner.domain.simulation.dynamics import checked_twin_result
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.programs import model_programs
from planner.plugins.scheduler.checker import check_schedule


def condition(component, goals, *, phase="precondition", value=0.0, operator=">=", unit="deg"):
    return {
        "name": "antenna-height",
        "component_id": component,
        "goal_ids": goals,
        "phase": phase,
        "state_source": "antenna_station",
        "expression": {
            "kind": "threshold",
            "field": "el_deg",
            "operator": operator,
            "value": value,
            "unit": unit,
        },
    }


def test_state_condition_is_bound_to_one_native_station_and_measured_at_action_entry():
    planner, physical, original = observing_system()
    value = deepcopy(original.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"], unit="rad")]
    before = physical.to_dict()
    result = planner.run_task(
        system_product("state", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.success
    report = result.twin.provenance["condition_assessment"]
    assert report["complete"] and len(report["checks"]) == 1
    row = report["checks"][0]
    assert row["samples"] == 1 and row["first_s"] == row["last_s"]
    assert row["units"] == {"value": "rad"}
    low, high = row["ranges"]["value"]
    assert 0 < low <= high < 2.0
    assert row["violated"] is False
    assert physical.to_dict() == before


def test_shared_observation_only_sends_the_condition_to_its_state_owner():
    planner, original = coordinated_system()
    value = deepcopy(original.data)
    component = value["observations"][0]["instrument_ids"][0]
    value["state_conditions"] = [condition(component, ["joint-first"])]
    intent = compile_system_program(planner, bind_system(planner, system_product("joint-state", value)))
    programs = model_programs(intent.snapshot)
    for name, (native, _) in programs.items():
        rules = native.goals.get("joint-first").parameters.get("routine_preconditions", [])
        assert bool(rules) is (name == "network-a")
    result = planner.evaluate(intent, repair_limit=0)
    assert result.feasible and result.twin.success
    for name, receipt in result.twin.provenance["model_results"].items():
        native = planner.project.get_item(receipt["name"])
        assert bool(native.provenance.get("condition_assessment")) is (name == "network-a")


@pytest.mark.parametrize(
    "phase,value,operator,code",
    [
        ("precondition", 1000.0, ">", "1087_ROUTINE_PRECONDITION"),
        ("abort", -1000.0, ">", "1069_ROUTINE_ABORT"),
    ],
)
def test_false_entry_or_true_abort_uses_real_model_feedback_and_excludes_later_execution(
    phase, value, operator, code
):
    planner, _, original = observing_system()
    baseline = planner.run_task(original, task="evaluate_experiment_system", repair_limit=0)
    definition = deepcopy(original.data)
    definition["state_conditions"] = [
        condition("antenna-0", ["common-first"], phase=phase, value=value, operator=operator)
    ]
    intent = compile_system_program(
        planner, bind_system(planner, system_product("rejected-state", definition))
    )
    candidate = ScheduleCandidate(
        name="trial",
        snapshot=intent.snapshot,
        goals=intent.goals,
        actions=[action.clone() for action in baseline.schedule.actions],
    )
    candidate = check_schedule(candidate, dynamics=False)
    assert candidate.status == "FEASIBLE"  # Без L3 физическое поле не объявлено проверенным.
    result = planner.simulate(candidate)
    assert not result.success and not result.executed_actions
    assert result.feedback.violations[-1].code == code
    assert result.feedback.violations[-1].observed["values"]["value"] > 0
    assert not result.provenance["condition_assessment"]["complete"]
    bad = result.clone()
    bad.executed_actions = [action.clone() for action in candidate.actions]
    with pytest.raises(PlannerError, match="CONDITION_TERMINATION_INVALID"):
        checked_twin_result(bad, candidate, expected_hash=schedule_hash(candidate))


@pytest.mark.parametrize("damage", ["field", "source", "unit", "scope", "model"])
def test_invalid_binding_is_rejected_before_models_run(damage):
    planner, physical, original = observing_system()
    value = deepcopy(original.data)
    spec = condition("antenna-0", ["common-first"])
    if damage == "field":
        spec["expression"]["field"] = "battery_charge_ah"
    elif damage == "source":
        spec["state_source"] = "spacecraft_resources"
    elif damage == "unit":
        spec["expression"]["unit"] = "m"
    elif damage == "scope":
        value["observations"][0]["instrument_ids"].remove("antenna-0")
    else:
        planner.registry.resolve("twin", physical.snapshot).spec.capabilities["routine_conditions"] = False
    value["state_conditions"] = [spec]
    with pytest.raises(PlannerError):
        compile_system_program(planner, bind_system(planner, system_product("invalid-state", value)))
    assert "simulate" not in planner.metrics.snapshot()


def test_twin_cannot_report_success_without_evidence_for_the_current_state_conditions():
    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"])]
    result = planner.run_task(
        system_product("verified", value), task="evaluate_experiment_system", repair_limit=0
    )
    result.twin.provenance.pop("condition_assessment")
    with pytest.raises(PlannerError, match="CONDITION_ASSESSMENT_REQUIRED"):
        checked_twin_result(
            result.twin, result.twin.schedule, expected_hash=schedule_hash(result.twin.schedule)
        )


@pytest.mark.parametrize("damage", ["stale", "empty", "units", "range", "late"])
def test_state_proof_cannot_be_reused_for_other_conditions_or_incomplete_checks(damage):
    planner, _, original = observing_system()
    value = deepcopy(original.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"])]
    result = planner.run_task(
        system_product("evidence", value), task="evaluate_experiment_system", repair_limit=0
    )
    proof = result.twin.provenance["condition_assessment"]
    if damage == "stale":
        proof["input_hash"] = "other"
    elif damage == "empty":
        proof["checks"] = []
    elif damage == "units":
        proof["checks"][0]["units"]["value"] = "m"
    elif damage == "range":
        proof["checks"][0]["ranges"]["value"] = [None, None]
    else:
        proof["checks"][0]["first_s"] += 1
    with pytest.raises(PlannerError, match="CONDITION_ASSESSMENT"):
        checked_twin_result(
            result.twin, result.twin.schedule, expected_hash=schedule_hash(result.twin.schedule)
        )


def external_twin(schedule, context):
    """Настоящая модель с другим именем L3; общий конструктор не выбирает её по ID."""
    from planner.plugins.twin.antenna.tracking.routines import condition_samples
    from planner.plugins.twin.antenna.tracking.state import forecast_state_reader
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    result = AntennaTwin().simulate_nominal(schedule, seed=context.seed)
    if result.success:
        reader = forecast_state_reader(schedule, result.telemetry)
        event = context.condition_event(
            result,
            lambda action, rule, entry: condition_samples(
                action, rule, entry, read_state=reader, quantum=schedule.snapshot.time_quantum_s
            ),
        )
        assert event is None
    return result


def external_scheduler(intent, context):
    from planner.domain import Action

    return [
        Action(
            name=goal.name,
            goal_id=goal.name,
            target_id=goal.target_id,
            kind=goal.kind,
            start_s=goal.windows[0].start_s,
            duration_s=goal.duration_s,
            resources=goal.resources,
            parameters=goal.parameters,
        )
        for goal in intent.goals.get_items()
    ]


def test_functional_external_l3_declares_the_same_state_contract_without_a_new_operation():
    from planner import MissionPlanner
    from planner.integration import Module, notebook_plugins

    original, physical, system = observing_system()
    module = Module(
        "external-state-model", "L3", external_twin, ("antennaarray",), condition_sources=("antenna_station",)
    )
    scheduler = Module("external-state-scheduler", "L2", external_scheduler, ("antennaarray",))
    physical.snapshot.profile.twin = module.name
    physical.snapshot.profile.scheduler = scheduler.name
    planner = MissionPlanner(original.project, plugins=notebook_plugins(module, scheduler))
    value = deepcopy(system.data)
    value["state_conditions"] = [condition("antenna-0", ["common-first"])]
    result = planner.run_task(
        system_product("external-state", value), task="evaluate_experiment_system", repair_limit=0
    )
    assert result.feasible and result.twin.provenance["condition_assessment"]["complete"]


def test_s02_source_uses_current_coordinates_and_native_orientation_margin():
    import runpy
    from pathlib import Path
    from planner import MissionPlanner
    from planner.plugins.twin.spacecraft.telemetry.state_conditions import spacecraft_state_sources

    program = runpy.run_path(str(Path(__file__).parents[3] / 'tutorials/scenarios/S02/main.py'))
    from planner.client.project_inputs import create_project
    project = create_project(program['run_experiment'])
    model = project.get_item('spacecraft-demo')
    fields = spacecraft_state_sources(model.snapshot)['soap_ephemeris']['fields']
    for body in ('earth', 'sun', 'moon'):
        assert fields[f'anti_{body}_margin_deg']['unit'] == 'deg'
        assert 'запас' in fields[f'anti_{body}_margin_deg']['title'].lower()
    original = model.goals.get('point-0').parameters['target_quaternion_wxyz']
    model.snapshot.config['sources'][0]['ra_rad'] += 0.02
    world = project.get_item('radiometer-world')
    on = [r for r in world.data['observations'] if r['target_id'] == 'synthetic-point']
    ids = [r['id'] for r in on]
    world.data['state_conditions'] = [dict(name='sun-reserve', component_id='spacecraft',
        state_source='soap_ephemeris', phase='abort', goal_ids=ids,
        expression=dict(kind='threshold', field='anti_sun_margin_deg', operator='<', value=2, unit='deg'))]
    world.data['constraints'] = [dict(name='when-visible', kind='hard',
        expression=dict(kind='formula', source='start >= 2 and start + duration <= 450', goal_ids=ids))]
    for row in on:
        row['predicates'] = {'env':['when-visible']}
    with MissionPlanner(project) as planner:
        bound = planner.run_task(world, task='bind_experiment_system')
        intent = planner.run_task(bound, task='compile_experiment_system')
        for identity in ids:
            params = intent.goals.get(identity).parameters
            assert params['target_quaternion_wxyz'] != original
            assert params['predicates']['env'] == ['when-visible']
            rule, = params['routine_abort_conditions']
            assert rule['expression']['state_fields'] == {'value':'anti_sun_margin_deg'}
            assert rule['units']['value'] == 'deg'
        assert not intent.goals.get('point-2').parameters.get('routine_abort_conditions')


def test_spacecraft_labels_and_available_states_share_telemetry_units():
    from types import SimpleNamespace
    from planner.plugins.twin.spacecraft.telemetry.label_sources import NATIVE_FIELDS, RESOURCE_FIELDS
    from planner.plugins.twin.spacecraft.telemetry.state_conditions import spacecraft_state_sources
    from planner.plugins.twin.spacecraft.telemetry.units import telemetry_units

    orientation = {'shield_face_constraints': [{'name': 'left'}], 'max_anti_body_angle_deg': {'Sun': 70.}}
    config = {'orientation': orientation, 'wheel_momentum_limits_nms': [1., 2.]}
    units = telemetry_units(2, orientation)
    assert all(units[key] == unit for key, unit in NATIVE_FIELDS.items())
    assert {key for key in RESOURCE_FIELDS if key not in units} == {
        'storage_lost_buffered_bytes', 'storage_lost_unwritten_bytes', 'storage_lost_initial_bytes'}
    for thermal in (False, True):
        config['resources'] = {'thermal': {'enabled': True}} if thermal else {}
        groups = spacecraft_state_sources(SimpleNamespace(config=config))
        for group in groups.values():
            assert all(units[key] == field['unit'] for key, field in group['fields'].items())
        assert ('temperature_k' in groups['spacecraft_resources']['fields']) == thermal
        assert 'rw_2' in groups['soap_telemetry']['fields'] and 'rw_3' not in groups['soap_telemetry']['fields']
        ephemeris = groups['soap_ephemeris']['fields']
        assert 'shield_left_margin_deg' in ephemeris and 'anti_moon_margin_deg' not in ephemeris
