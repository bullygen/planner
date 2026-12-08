"""КРСДБ: каталог/контракты/видимость и GDS. L3 fixture проверяет протокол.

Нативную динамику и L4 отдельно исполняет tutorial 18; fixture не её замена.
"""

import pytest
from copy import deepcopy

from planner.domain import DynamicConstraintFeedback, ExperimentIntent, TwinRunResult, Violation
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.svlbi_calibration import calibration_targets
from planner.plugins.science.svlbi import VisibilityObservationEngine
from tests.planner.fixtures.interferometry import catalogue_demo_intent
from planner.plugins.scheduler.spacecraft.interferometry_calibration import calibration_options


class TwinFixture:
    """Фактическую механику не моделирует; необязательный отказ по ID источника."""

    def __init__(self, reject_source=None):
        self.reject_source = reject_source

    def simulate_nominal(self, plan, seed=42):
        actions = sorted(plan.actions, key=lambda a: a.start_s)
        quaternion = actions[-1].parameters["target_quaternion_wxyz"] if actions else plan.scenario.config["soap_payload"]["spacecraft"]["quaternion"]
        failed = any(a.target_id == self.reject_source for a in actions)
        return TwinRunResult(name="protocol-fixture", schedule=plan, success=not failed, executed_actions=[] if failed else actions,
            final_state={"quaternion_wxyz": quaternion, "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="fixture", violations=[Violation(name="failure", code="FIXTURE_FAILURE",
                message="Отказ тестового oracle")] if failed else []))


def planned(*, scientific=False):
    intent = catalogue_demo_intent()
    if scientific:
        from tests.planner.interferometry.svlbi_cases import scientific_execution
        reference = scientific_execution(station_count=3)
        intent.scenario.profile.observation, intent.scenario.profile.science = 'visibility', 'image'
        intent.scenario.config['science'] = deepcopy(reference.schedule.scenario.config['science'])
    return GdsScheduler(TwinFixture()).plan(intent)


def test_calibrator_catalogue_needs_no_proposed_scan_windows():
    intent = catalogue_demo_intent()
    goal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    goal.windows = []
    for contract in intent.scenario.config['svlbi_calibration']['contracts'].values():
        contract.pop('windows_s')
    options, _ = calibration_options(intent.scenario, intent.goals, goal)
    assert {row['goal'].target_id for row in options} == {'synthetic-near', 'synthetic-far'}
    for row in options:
        assert not row['goal'].windows


def test_selected_calibration_recomputes_recording_bus_demand():
    from planner.plugins.scheduler.spacecraft.spacecraft_downlink import apply_recording_bus
    from planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
    intent = catalogue_demo_intent()
    goal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    apply_recording_bus(goal, 'shared_bus')
    for contract in intent.scenario.config['svlbi_calibration']['contracts'].values():
        contract['recording_streams'][0]['streams'] += 1
    options, _ = calibration_options(intent.scenario, intent.goals, goal)
    assert options
    for option in options:
        selected = option['goal']
        streams = selected.parameters['recording_streams']
        expected = sum(recording_rates(streams, len(streams[0]['group_fractions']))) * 8
        assert 'shared_bus' in selected.resources
        assert selected.parameters['recording_bus_resource'] == 'shared_bus'
        assert selected.parameters['resource_demands']['shared_bus'] == expected


def test_selection_roundtrip_canonical_catalogue_and_separate_service():
    intent = catalogue_demo_intent()
    original = intent.to_dict()
    result = GdsScheduler(TwinFixture()).plan(intent)
    require_checked(result)
    assert intent.to_dict() == original
    require_checked(type(result).from_dict(result.to_dict()))
    cal = next(a for a in result.actions if a.kind == "calibration_scan")
    service = next(a for a in result.actions if a.goal_id == cal.parameters["service_goal_id"])
    assert cal.target_id == service.target_id == "synthetic-near"
    assert cal.target_id not in {s["source_id"] for s in result.scenario.config["sources"]}
    assert service.get_end_s() == cal.start_s
    assert service.parameters["target_quaternion_wxyz"] == cal.parameters["target_quaternion_wxyz"]
    report = result.diagnostics["svlbi_calibration_selection"]
    assert report["combinations"] == 2 and report["searched_all_assignments"]
    assert report["excluded"][cal.goal_id][0]["reasons"] == ["variability:GP3"]
    assert not report["global_optimum_proven"]


def test_physical_oracle_rejection_continues_to_next_catalogue_source():
    result = GdsScheduler(TwinFixture("synthetic-near")).plan(catalogue_demo_intent())
    require_checked(result)
    assert next(a for a in result.actions if a.kind == "calibration_scan").target_id == "synthetic-far"
    assert result.diagnostics["svlbi_calibration_selection"]["attempts"][0]["status"] != "FEASIBLE"


@pytest.mark.parametrize("mutation,code", [
    ("power", "1354_SVLBI_CALIBRATION_QUALITY_INVALID"),
    ("request", "0007_ACTION_LINK_CHANGED"),
    ("outage", "1357_SVLBI_CALIBRATION_VISIBILITY"),
    ("below_horizon", "1357_SVLBI_CALIBRATION_VISIBILITY"),
    ("expired", "1354_SVLBI_CALIBRATION_QUALITY_INVALID"),
    ("coordinates", "0194_CALIBRATION_SOURCE_CONFLICT"),
])
def test_manual_recheck_and_l4_cannot_bypass_calibration_requirements(mutation, code):
    from tests.planner.interferometry.svlbi_cases import visibility_settings
    result = planned()
    result.scenario.profile.observation, result.scenario.profile.science = 'visibility', 'image'
    # Complete instrument/sky settings reach the sequence gate. There is no
    # delay model: invalid calibration must be rejected before native science.
    result.scenario.config['science'] = visibility_settings('synthetic-image-source')
    cal = next(a for a in result.actions if a.kind == "calibration_scan")
    config = result.scenario.config
    if mutation == "power":
        cal.parameters["additional_power_w"] = 0.
    elif mutation == "request":
        cal.parameters["calibration_request"]["max_fractional_variability"] = 1.
    elif mutation == "outage":
        config["stations"][0]["unavailable"] = [[cal.start_s, cal.get_end_s()]]
    elif mutation == "below_horizon":
        config["stations"][0]["ecef_m"] = [-x for x in config["stations"][0]["ecef_m"]]
    elif mutation == "expired":
        # Срок истекает в середине скана; допустимость начала недостаточна.
        age = (cal.start_s + cal.duration_s / 2) / 86400
        cal.parameters["calibration_request"]["max_measurement_age_days"] = age
        result.goals.get(cal.goal_id).parameters["calibration_request"]["max_measurement_age_days"] = age
    else:
        config["sources"].append(dict(config["sources"][0], source_id=cal.target_id))
    assert code in {v.code for v in check_schedule(result).violations}
    execution = TwinRunResult(name="unsafe-fixture", schedule=result, success=True, executed_actions=result.actions,
        feedback=DynamicConstraintFeedback(name="fixture"))
    with pytest.raises(PlannerError, match="SVLBI_SEQUENCE_INVALID"):
        VisibilityObservationEngine().generate(execution)


def test_measurement_validity_clips_windows_and_fixed_selection_still_checks_quality():
    intent = catalogue_demo_intent()
    goal = next(g for g in intent.goals.get_items() if g.kind == "calibration_scan")
    goal.parameters["calibration_request"]["max_measurement_age_days"] = 100. / 86400
    options, _ = calibration_options(intent.scenario, intent.goals, goal)
    assert len(options) == 2 and all(o["goal"].windows[0].end_s == 100 for o in options)
    goal.parameters["calibration_request"]["source_id"] = "synthetic-variable"
    options, rejected = calibration_options(intent.scenario, intent.goals, goal)
    assert not options and any("variability:GP3" in r["reasons"] for r in rejected)


def test_local_repair_preserves_science_and_locked_pairs_are_not_reassigned():
    first = planned()
    cal = next(a for a in first.actions if a.kind == "calibration_scan")
    pair = [cal.goal_id, cal.parameters["service_goal_id"]]
    first.goals.get(cal.goal_id).parameters["calibration_request"]["source_id"] = "synthetic-far"
    result = GdsScheduler(TwinFixture()).repair(first, DynamicConstraintFeedback(name="reselect"),
        window_s=[36., 180.], goal_ids=pair)
    require_checked(result)
    assert next(a for a in result.actions if a.kind == "calibration_scan").target_id == "synthetic-far"
    assert [a.to_dict() for a in first.actions if a.start_s < 36.] == [a.to_dict() for a in result.actions if a.start_s < 36.]
    intent = ExperimentIntent(name="locked", scenario=result.scenario.clone(), goals=result.goals.clone())
    intent.scenario.config["locked_actions"] = [a.to_dict() for a in result.actions if a.goal_id in pair]
    assert not calibration_targets(intent)


def test_budget_and_structure_teacher_do_not_claim_physical_selection():
    intent = catalogue_demo_intent()
    intent.scenario.config["svlbi_calibration"]["max_combinations"] = 1
    result = GdsScheduler(TwinFixture()).plan(intent)
    require_checked(result)
    assert not result.diagnostics["svlbi_calibration_selection"]["searched_all_assignments"]
    with pytest.raises(PlannerError, match="CALIBRATION_PHYSICS_REQUIRED"):
        GdsScheduler(physical_checks=False).plan(intent)


def test_production_and_explicit_catalogue_require_request():
    intent = catalogue_demo_intent()
    goal = next(g for g in intent.goals.get_items() if g.kind == "calibration_scan")
    goal.parameters.pop("calibration_request")
    with pytest.raises(PlannerError, match="SVLBI_CALIBRATION_REQUEST_INVALID"):
        GdsScheduler(TwinFixture()).plan(intent)


def test_station_without_required_band_is_not_treated_as_participating():
    intent = catalogue_demo_intent()
    intent.scenario.config["stations"][0]["sefd_jy"] = {}
    with pytest.raises(PlannerError, match="SVLBI_CALIBRATION_REQUEST_INVALID"):
        GdsScheduler(TwinFixture()).plan(intent)




@pytest.mark.parametrize('count', [1, 2, 4])
def test_catalogue_calibration_accepts_user_selected_observation_counts(count):
    intent = catalogue_demo_intent()
    calibration = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    observations = [g for g in intent.goals.get_items() if g.kind == 'science_scan']
    if count > len(observations):
        extra = observations[0].clone()
        extra.name = 'additional-observation'
        intent.goals.add(extra)
        observations.append(extra)
    calibration.parameters['calibrates_goal_ids'] = [g.name for g in observations[:count]]
    calibration.parameters['user_measurement_label'] = 'my-calibration'
    calibration.parameters.pop('service_goal_id')
    options, _ = calibration_options(intent.scenario, intent.goals, calibration)
    assert options and all(o['service'] is None for o in options)
    assert all(len(o['goal'].parameters['calibrates_goal_ids']) == count for o in options)
    assert all(o['goal'].parameters['user_measurement_label'] == 'my-calibration' for o in options)


def test_calibrator_must_satisfy_angular_limit_for_every_selected_source():
    import math
    intent = catalogue_demo_intent()
    calibration = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    observations = [g for g in intent.goals.get_items() if g.kind == 'science_scan']
    remote = deepcopy(intent.scenario.config['sources'][0])
    remote.update(source_id='other-science-source', ra_rad=(remote['ra_rad'] + math.pi) % (2 * math.pi))
    intent.scenario.config['sources'].append(remote)
    observations[1].target_id = remote['source_id']
    calibration.parameters['calibrates_goal_ids'] = [g.name for g in observations[:2]]
    options, rejected = calibration_options(intent.scenario, intent.goals, calibration)
    assert not options and any('angular_separation' in row['reasons'] for row in rejected)


def test_catalogue_planning_does_not_insert_unrequested_service():
    from planner.domain import Goals
    intent = catalogue_demo_intent()
    calibration = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    service_id = calibration.parameters.pop('service_goal_id')
    remaining = Goals(name='explicit-actions')
    for goal in intent.goals.get_items():
        if goal.name != service_id:
            remaining.add(goal)
    intent.goals = remaining
    intent.scenario.config['constraints'] = [rule for rule in intent.scenario.config['constraints']
        if service_id not in (rule['expression']['before'], rule['expression']['after'])]
    result = GdsScheduler(TwinFixture()).plan(intent)
    require_checked(result)
    selected = next(a for a in result.actions if a.kind == 'calibration_scan')
    assert 'service_goal_id' not in selected.parameters
    assert service_id not in {a.goal_id for a in result.actions}


def test_calibration_prefix_defers_only_unplaced_observation_links():
    from planner.domain import Goals
    from planner.plugins.scheduler.spacecraft.observation_sequence import sequence_violations
    complete = planned()
    calibration = next(a for a in complete.actions if a.kind == 'calibration_scan')
    selected = {calibration.goal_id, calibration.parameters['service_goal_id']}
    prefix = complete.clone()
    prefix.actions = [a for a in prefix.actions if a.goal_id in selected]
    prefix.goals = Goals(name='prefix')
    for key in selected:
        prefix.goals.add(complete.goals.get(key).clone())
    assert not sequence_violations(prefix, allow_pending=True)
    assert sequence_violations(prefix)
