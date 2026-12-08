"""Каталог, исполняемые цели, survey hierarchy, раздельная L4 completion.

ReplayFixture здесь проверяет контракты приложения, не физику КА.
"""

import math
from collections import Counter
from copy import deepcopy

import erfa
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from planner.domain import Action, DynamicConstraintFeedback, Goals, ScheduleCandidate, TimeWindow, TwinRunResult
from planner.plugins.science.data_products import calibration_catalogue
from planner.domain.hierarchy import flatten_node
from planner.domain.plans import insert_block
from planner.errors import PlannerError
from planner.physics.astrometry.calibration import CalibrationSourceSelector
from planner.physics.astrometry.geometry import unit_direction
from planner.physics.spacecraft.orientation import attitude_for_target
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference
from planner.plugins.twin.spacecraft.soap_twin import action_sequence
from tests.planner.fixtures.spacecraft import demo_intent
from planner.plugins.science.spacecraft.catalogue_inputs import generate_catalogue
from planner.plugins.science.spacecraft.catalogue_inputs import goals_from_catalogue
from planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal
from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_block
from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_intent


ORIENTATION = {"telescope_axis_body": [1., 0., 0.], "reference_axis_body": [0., 0., 1.]}


def contract():
    return {"roll_rad": 0., "pointing_tolerance_rad": 1e-4, "partial_science_allowed": False,
            "instrument": {"name": "test-receiver", "provenance": {"synthetic": True},
                           "exclusive_resources": ["receiver"], "additional_power_w": 20.,
                           "bands": [], "recording_streams": []}}


def action_for(goal, start=0.):
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                  duration_s=goal.duration_s, start_s=start, resources=goal.resources, parameters=goal.parameters)


def survey_sources():
    """24 явных синтетических записи; тест обзора не генерирует большой каталог."""
    return [{"source_id": f"fixture-survey-{i}", "frame": "ICRF", "enabled": True,
             "ra_rad": .01 * i, "dec_rad": .1, "mode": "spectral_survey",
             "priority": 1., "scientific_value": 1., "urgency": 0.} for i in range(24)]


def test_catalogue_modes_caps_and_compiled_point_contract():
    configuration = {'count': 20, 'exclusion_radius_deg': 10., 'too_fraction': .2,
        'modes': ['point'] * 16 + ['scan_bkna'] * 2 + ['scan_spacecraft', 'spectral_survey'],
        'duration_ranges_s': {'point': [1200., 3600.]}}
    rows = generate_catalogue(**configuration)
    assert rows == generate_catalogue(**configuration) and rows != generate_catalogue(**configuration, seed=43)
    assert Counter(s["mode"] for s in rows) == {"point": 16, "scan_bkna": 2, "scan_spacecraft": 1, "spectral_survey": 1}
    assert sum(s["low_priority_too"] for s in rows) == 4
    pole = np.array([0., -math.sin(erfa.obl06(2451545., 0.)), math.cos(erfa.obl06(2451545., 0.))])
    assert all(abs(unit_direction(s["ra_rad"], s["dec_rad"]) @ pole) <= math.cos(math.radians(10)) for s in rows)
    assert all(s["duration_range_s"] is None for s in rows if s["mode"] == "spectral_survey")
    selected = [s for s in rows if s["mode"] == "point"][:8]
    contracts = {s["source_id"]: contract() for s in selected}
    goals = goals_from_catalogue(selected, 86400., contracts=contracts, orientation=ORIENTATION)
    for goal, source in zip(goals.get_items(), selected):
        assert goal.windows == []
        assert goal.duration_s % 60 == 0 and 1200 <= goal.duration_s <= 3600
        assert goal.resources == ["spacecraft", "receiver"] and goal.parameters["additional_power_w"] == 20
        assert np.allclose(Rotation.from_quat(goal.parameters["target_quaternion_wxyz"], scalar_first=True).apply([1, 0, 0]),
                           unit_direction(source["ra_rad"], source["dec_rad"]))
    with pytest.raises(PlannerError, match="OBSERVATION_CONTRACT_MISSING"):
        goals_from_catalogue(selected, 86400., contracts={}, orientation=ORIENTATION)
    with pytest.raises(PlannerError, match="OBSERVATION_CONTRACT_MISSING"):
        goals_from_catalogue([next(s for s in rows if s["mode"] == "spectral_survey")], 86400., contracts={}, orientation=ORIENTATION)


def test_bkna_is_an_instrument_contract_and_real_body_hold():
    source = generate_catalogue(count=1, modes=["scan_bkna"])[0]
    value = contract()
    value["instrument"]["exclusive_resources"].append("bkna")
    value["instrument_contract"] = {"model": "duration_resource_contract", "provenance": {"synthetic": True},
        "duration_range_s": [3601., 7200.], "exclusive_resources": ["bkna"],
        "scan": {"trajectory": "caller-specified-raster", "height_rad": .01, "width_rad": .02,
                 "position_angle_rad": 0., "rate_rad_s": 1e-5}}
    goal = observation_goal(source, duration_s=3660., windows=[TimeWindow(name="w", start_s=0., end_s=7200.)],
                            contract=value, orientation=ORIENTATION)
    plan = ScheduleCandidate(name="bkna", scenario=demo_intent().scenario, goals=Goals(name="goals"), actions=[action_for(goal)])
    assert action_sequence(plan)[0].kind == "stop"
    plan.actions[0].parameters["soap"] = {"kind": "scan", "velocity_rad_s": [0, 0, 1e-5]}
    with pytest.raises(PlannerError, match="INSTRUMENT_CONTRACT_INVALID"):
        action_sequence(plan)


def test_spacecraft_scan_uses_time_varying_reference_and_strict_coverage():
    source = generate_catalogue(count=1, modes=["scan_spacecraft"])[0]
    value = contract()
    start = Rotation.from_quat(attitude_for_target(unit_direction(source["ra_rad"], source["dec_rad"]),
                               [1, 0, 0], [0, 0, 1], 0.), scalar_first=True)
    end = start * Rotation.from_rotvec([0, 0, .02])
    value.update(velocity_rad_s=[0., 0., .02 / 3660], max_angular_rate_rad_s=[.001] * 3,
                 attitude_trajectory={"offset_s": [0., 3660.], "quaternion_wxyz": [start.as_quat(scalar_first=True).tolist(), end.as_quat(scalar_first=True).tolist()]})
    goal = observation_goal(source, duration_s=3660., windows=[TimeWindow(name="w", start_s=0., end_s=7200.)],
                            contract=value, orientation=ORIENTATION)
    reference = pointing_reference(goal.parameters, goal.duration_s)
    assert (start.inv() * reference(1830.)).magnitude() == pytest.approx(.01)
    assert (reference(3660.).inv() * end).magnitude() < 1e-12
    invalid = deepcopy(goal.parameters)
    invalid["attitude_trajectory"]["offset_s"][-1] = 3600.
    with pytest.raises(PlannerError, match="POINTING_CONTRACT_INVALID"):
        pointing_reference(invalid, goal.duration_s)


def test_survey_twenty_four_points_are_one_movable_block_and_preserve_science():
    scenario = demo_intent().scenario
    scenario.horizon_s = 28800.
    rows = survey_sources()
    scenario.config["sources"] = rows
    contracts = {s["source_id"]: contract() | {"required_exposure_s": 600.} for s in rows}
    survey = spectral_survey_intent(scenario, rows, name="survey", start_s=0., end_s=14400.,
                                    contracts=contracts, orientation=ORIENTATION)
    plan = ScheduleCandidate(name="survey-plan", scenario=survey.scenario, goals=survey.goals,
                              actions=[action_for(g, i * 600.) for i, g in enumerate(survey.goals.get_items())])
    class ReplayFixture:
        def simulate_nominal(self, plan, seed):
            return TwinRunResult(name="contract-only", schedule=plan, success=True, executed_actions=plan.actions,
                                 feedback=DynamicConstraintFeedback(name="feedback"))
    checked = check_schedule(plan, dynamics=True, spacecraft_twin=ReplayFixture())
    block = spectral_survey_block(checked, "survey", start_s=0., end_s=14400.)
    assert len(block.children) == 24 and len(flatten_node(block)) == 24
    assert block.mode == "EXPANDABLE" and block.expansion_allowed
    empty = ScheduleCandidate(name="empty", scenario=scenario.clone(), goals=Goals(name="empty-goals"))
    moved = insert_block(empty, block, 14400., {}, name="afternoon")
    assert moved.status == "DRAFT" and moved.actions[-1].get_end_s() == 28800
    assert check_schedule(moved).status == "FEASIBLE"
    for goal, original in zip(moved.goals.get_items(), survey.goals.get_items()):
        assert goal.priority == original.priority and goal.parameters == original.parameters
    contracts[rows[0]["source_id"]]["required_exposure_s"] = 660.
    with pytest.raises(PlannerError, match="SURVEY_EXPOSURE_OVERFLOW"):
        spectral_survey_intent(scenario, rows, name="overflow", start_s=0., end_s=14400., contracts=contracts, orientation=ORIENTATION)


def test_scientific_value_urgency_and_too_are_not_priority_weighted_sum():
    source = demo_intent(exposure_s=3.)
    first, second = source.goals.get_items()
    first.parameters.update(scientific_value=100., urgency=2., survey_id="survey")
    first.priority = .1
    second.parameters.update(scientific_value=1., urgency=100., low_priority_too=True, survey_id="survey")
    second.optional = True
    plan = ScheduleCandidate(name="partial", scenario=source.scenario, goals=source.goals,
                              actions=[action_for(first, first.windows[0].start_s)])
    twin = TwinRunResult(name="partial", schedule=plan, success=True, executed_actions=plan.actions,
                         feedback=DynamicConstraintFeedback(name="feedback"))
    result = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    assert result.metric_units["exposure_s"] == "s"
    assert result.metric_units["scientific_value"] == "1"
    assert result.metrics["scientific_value"] == 100. and result.metrics["completed_urgency"] == 2.
    assert result.metrics["science_completion"] == pytest.approx(.1 / 1.1)
    assert result.metrics["mandatory_completion_fraction"] == 1.
    assert result.metrics["too_completion_fraction"] == 0. and result.metrics["too_skipped_count"] == 1
    assert result.metrics["completion_by_survey"]["survey"]["completion_fraction"] == .5
    assert result.metrics["observation_status"][second.name] == "SKIPPED"


def test_survey_multistart_uses_gds_and_physical_callback_receipts():
    scenario = demo_intent().scenario
    scenario.horizon_s, scenario.time_quantum_s = 18000., 60.
    scenario.config["transition"].update(duration_grid_s=[60.], max_native_evaluations=1000)
    scenario.config["gds"].update(iterations=5, repair_steps=5)
    rows = survey_sources()[:3]
    scenario.config["sources"] = rows
    survey = spectral_survey_intent(scenario, rows, name="survey", start_s=0., end_s=18000.,
        contracts={s["source_id"]: contract() | {"required_exposure_s": 600.} for s in rows}, orientation=ORIENTATION)
    survey.decisions["preferred_starts_s"] = {g.name: 120. + i * 720. for i, g in enumerate(survey.goals.get_items())}
    empty = ScheduleCandidate(name="mission", scenario=scenario.clone(), goals=Goals(name="goals"))
    class StateReplay:
        SCENARIOS = ('spacecraft',)
        calls = 0
        def simulate_nominal(self, plan, seed):
            self.calls += 1
            ordered = sorted(plan.actions, key=lambda a: a.start_s)
            quat = ordered[-1].parameters["target_quaternion_wxyz"] if ordered else scenario.config["soap_payload"]["spacecraft"]["quaternion"]
            return TwinRunResult(name="contract-fixture", schedule=plan, success=True,
                final_state={"quaternion_wxyz": quat, "angular_velocity_body_rad_s": [0., 0., 0.]},
                executed_actions=plan.actions, feedback=DynamicConstraintFeedback(name="feedback"))
    replay = StateReplay()
    forward = survey.decisions["preferred_starts_s"]
    reverse = {goal.name: 120. + i * 720. for i, goal in enumerate(reversed(survey.goals.get_items()))}
    original = survey.to_dict()
    result = plan_spectral_survey(empty, survey, restarts=2, spacecraft_twin=replay, initial_starts_s=[forward, reverse])
    assert survey.to_dict() == original
    receipt = result.diagnostics["survey_search"]
    assert [trial['seed'] for trial in receipt['trials']] == [survey.seed, survey.seed + 1]
    assert all('initial_starts_s' not in trial for trial in receipt['trials'])
    # Версия MSB может иметь другое имя, survey_id остаётся ID научной группы.
    from planner import MissionPlanner
    from planner.runtime.registry import default_registry, engine_spec
    from planner.domain import MissionProject
    replay.spec = engine_spec(StateReplay, 'twin', 'soap')
    registry = default_registry()
    registry.engines[('twin', 'soap')] = replay
    project = MissionProject(name='survey-operations')
    survey.name = 'survey-version-2'
    project.add_item(survey)
    project.add_item(empty)
    planner = MissionPlanner(project, registry=registry)
    planned = planner.run_task(survey, restarts=1, task='plan_survey')
    saved = planner.run_task(planned, survey_id='survey', start_s=0., end_s=18000., task='save_survey_block')
    assert len(saved.children) == len(rows) and saved.mode == 'EXPANDABLE'
    with_mission = planner.run_task(empty, survey_name=survey.name, restarts=1, task='plan_survey')
    assert with_mission.status == 'FEASIBLE'
    restored = MissionProject.from_dict(project.to_dict())
    assert restored.get_item(saved.name).contract.science_contract['points'] == len(rows)
    assert result.status == "FEASIBLE" and replay.calls > len(rows)
    assert sum(a.kind == "spectral_survey" for a in result.actions) == len(rows)
    assert len(receipt["trials"]) == 2 and not receipt["global_optimum_proven"]
    assert receipt["selected_slew_duration_s"] == min(t["slew_duration_s"] for t in receipt["trials"] if t["status"] == "FEASIBLE")


    # The 24-point commissioning plan is an explicit schedule. Its repair uses
    # its actual times and passes each retained point through the same L3 callbacks.
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    full_rows = survey_sources()
    full_scenario = scenario.clone()
    full_scenario.config['sources'] = full_rows
    full_survey = spectral_survey_intent(full_scenario, full_rows, name='full-survey', start_s=0., end_s=18000.,
        contracts={s['source_id']: contract() | {'required_exposure_s': 600.} for s in full_rows}, orientation=ORIENTATION)
    prior = ScheduleCandidate(name='commissioned-plan', scenario=full_survey.scenario, goals=full_survey.goals,
        actions=[action_for(g, 120. + i * 720.) for i, g in enumerate(full_survey.goals.get_items())])
    updated = GdsScheduler(spacecraft_twin=replay).repair(prior, DynamicConstraintFeedback(name='feedback'))
    assert updated.status == 'FEASIBLE'
    assert sum(a.kind == 'spectral_survey' for a in updated.actions) == 24


def test_calibrator_uses_quality_role_and_certified_slew_not_angular_distance():
    sources = [{"source_id": name, "frame": "ICRF", "ra_rad": ra, "dec_rad": 0., "priority": 1., "roles": [role],
                "measurements": {"GP2": {"epoch_utc": "2026-01-01T00:00:00Z", "evidence_ref": "test-fixture",
                                          "flux_jy": 2., "compact_fraction": .9, "fractional_variability": .01}}}
               for name, ra, role in [("near", .01, "phase"), ("far", .02, "phase"), ("wrong-role", 0., "flux"), ("disabled", 0., "phase")]]
    sources[-1]["enabled"] = False
    catalogue = calibration_catalogue(name="calibrators", sources=sources)
    probes = []
    def probe(source):
        probes.append(source["source_id"])
        return {"success": True, "duration_s": 30. if source["source_id"] == "far" else 60., "certificate": "test-oracle"}
    result = CalibrationSourceSelector().select_for_observation({"frame": "ICRF", "ra_rad": 0., "dec_rad": 0.}, catalogue,
        role="phase", transition_probe=probe, bands=["GP2"], max_separation_deg=10., minimum_flux_jy={"GP2": 1.},
        minimum_compactness=.8, max_fractional_variability=.1, epoch_utc="2026-01-02T00:00:00Z",
        max_measurement_age_days=30., visibility_check=lambda s: True)
    assert result["selected"]["source_id"] == "far" and set(probes) == {"near", "far"}
    assert any(s["source_id"] == "wrong-role" for s in result["rejected"])
    assert any(s["source_id"] == "disabled" and s["reasons"] == ["disabled"] for s in result["rejected"])
    invalid = deepcopy(sources)
    invalid[0]["measurements"]["GP2"]["flux_jy"] = math.nan
    with pytest.raises(PlannerError, match="DATA_CONTENT_INVALID"):
        calibration_catalogue(name="bad", sources=invalid)


def test_survey_search_counts_calibrator_slews_in_the_validated_block(monkeypatch):
    """Два заданных размещения и настоящий сборщик блока; без поиска/исполнения миссии."""
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import transition_action
    from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import goal_for_transition
    scenario = demo_intent(exposure_s=2., scan_count=1).scenario
    scenario.horizon_s = 18000.
    rows = survey_sources()
    scenario.config["sources"] = rows
    survey = spectral_survey_intent(scenario, rows, name="survey", start_s=0., end_s=18000.,
        contracts={s["source_id"]: contract() | {"required_exposure_s": 600.} for s in rows}, orientation=ORIENTATION)
    empty = ScheduleCandidate(name="empty", scenario=scenario.clone(), goals=Goals(name="empty-goals"))
    durations = iter([(2., 100.), (5., 1.)])

    class AcceptedLayout:
        def simulate_nominal(self, plan, seed):
            return TwinRunResult(name="layout-only-fixture", schedule=plan, success=True,
                                 feedback=DynamicConstraintFeedback(name="layout"))

    def layouts(self, candidate, feedback, **kwargs):
        science_s, calibration_s = next(durations)
        goals = candidate.goals.clone()
        first = goals.get_items()[0]
        cal = first.clone()
        cal.name, cal.kind, cal.duration_s = "explicit-calibration", "calibration", 1.
        cal.parameters.pop("survey_id")
        cal.parameters.update(calibrates_goal_id=first.name, produces_observations=False)
        goals.add(cal)
        science_transition = transition_action(first, calibration_s + 1., science_s, candidate.scenario.config)
        cal_transition = transition_action(cal, 0., calibration_s, candidate.scenario.config)
        science_transition.kind = 'slew_spacecraft'
        cal_transition.kind = 'custom_calibration_slew'
        actions = [action_for(goal, 120. + index * 600.) for index, goal in enumerate(candidate.goals.get_items())]
        actions.extend([action_for(cal, calibration_s), science_transition, cal_transition])
        for transition in (science_transition, cal_transition):
            goals.add(goal_for_transition(transition))
        result = check_schedule(ScheduleCandidate(name="layout", scenario=candidate.scenario, goals=goals, actions=actions),
                                dynamics=True, spacecraft_twin=AcceptedLayout())
        assert result.status == "FEASIBLE", [v.code for v in result.violations]
        return result

    monkeypatch.setattr(GdsScheduler, "repair", layouts)
    result = plan_spectral_survey(empty, survey, restarts=2)
    receipt = result.diagnostics["survey_search"]
    assert [trial["slew_duration_s"] for trial in receipt["trials"]] == [102., 6.]
    assert receipt["selected_slew_duration_s"] == 6.
    assert spectral_survey_block(result, "survey", start_s=0., end_s=18000.).provenance["slew_duration_s"] == 6.


def test_survey_rejects_foreign_activity_inside_block_but_keeps_explicit_holds():
    """Паузы обзора не превращаются в разрешение вставить постороннюю задачу."""
    from planner.domain import ObservationGoal
    from planner.plugins.scheduler.spacecraft.spacecraft_callbacks import goal_for_transition
    from planner.plugins.scheduler.spacecraft.spacecraft_controls import idle_hold_actions
    scenario = demo_intent().scenario
    scenario.horizon_s = 18000.
    scenario.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    rows = survey_sources()
    scenario.config['sources'] = rows
    survey = spectral_survey_intent(scenario, rows, name='survey', start_s=0., end_s=18000.,
        contracts={s['source_id']: contract() | {'required_exposure_s': 600.} for s in rows}, orientation=ORIENTATION)
    actions = [action_for(g, 120. + i * 720.) for i, g in enumerate(survey.goals.get_items())]
    goals = survey.goals.clone()
    for hold in idle_hold_actions(actions, scenario.config):
        actions.append(hold)
        goals.add(goal_for_transition(hold))
    class ContractFixture:
        def simulate_nominal(self, schedule, seed):
            return TwinRunResult(name='structure-fixture', schedule=schedule, success=True,
                                 feedback=DynamicConstraintFeedback(name='feedback'))
    checked = check_schedule(ScheduleCandidate(name='with-holds', scenario=scenario, goals=goals, actions=actions),
                             dynamics=True, spacecraft_twin=ContractFixture())
    assert checked.status == 'FEASIBLE'
    block = spectral_survey_block(checked, 'survey', start_s=0., end_s=18000.)
    assert len(block.children) == 24
    assert sum(a.kind == 'attitude_hold' for a in flatten_node(block)) == 24
    # Заменить одну удерживающую команду независимой служебной задачей в той же паузе.
    edited = checked.clone()
    held = next(a for a in edited.actions if a.kind == 'attitude_hold')
    edited.actions = [a for a in edited.actions if a.name != held.name]
    held_goal = edited.goals.get(held.goal_id)
    held_goal.optional = True
    external = ObservationGoal(name='unrelated', kind='service', target_id=held.target_id,
                               duration_s=held.duration_s, resources=['spacecraft'])
    edited.goals.add(external)
    edited.actions.append(action_for(external, held.start_s))
    verified = check_schedule(edited, dynamics=True, spacecraft_twin=ContractFixture())
    assert verified.status == 'FEASIBLE'
    with pytest.raises(PlannerError, match='SURVEY_INTERRUPTED'):
        spectral_survey_block(verified, 'survey', start_s=0., end_s=18000.)
