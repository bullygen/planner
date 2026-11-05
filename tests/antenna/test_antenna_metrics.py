"""Аналитические короткие проверки полного covariance и фактического темпа сети."""

import numpy as np
import pytest
from scipy.linalg import cho_factor

from mission_planner.domain import SyntheticDataset
from mission_planner.plugins.science.antenna.antenna_metrics import eop_information_curve
from mission_planner.plugins.science.antenna.antenna_metrics import observation_speed
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def correlated_data():
    scenario = demo_intent(scan_count=2).scenario
    scenario.profile.observation, scenario.profile.science = "eop", "fisher"
    scenario.config["science"] = {}
    scenario.config["objectives"] = [{"name":"sigma_ut1", "source":"science", "metric":"sigma_ut1_s", "direction":"min", "unit":"s"}]
    scenario.config["science"]["prior_covariance_scaled"] = (np.eye(3)*100).tolist()
    scenario.config["science"]["eop_sigma_thresholds"] = {"sigma_xp_rad": .85, "sigma_yp_rad": .85, "sigma_ut1_s": .85}
    covariance = np.eye(6) * .8 + .2
    design = np.vstack((np.eye(3), np.eye(3)))
    return SyntheticDataset(name="linear-fixture", scenario=scenario, schedule_hash="fixture",
        records=[{"scan_end_s": 10. if i < 3 else 20.} for i in range(6)],
        arrays={"design": design.tolist(), "covariance": covariance.tolist(), "parameter_scales": [1., 1., 1.]})


def test_prefix_gls_matches_separate_correlated_solve_and_has_no_future_leakage():
    data = correlated_data()
    result = eop_information_curve(data, noise_factor=cho_factor(data.arrays["covariance"]))
    assert result["time_to_threshold_s"] == 20. and not result["prior_alone"]
    for point, count in zip(result["curve"][1:], (3, 6)):
        a = np.asarray(data.arrays["design"])[:count]
        c = np.asarray(data.arrays["covariance"])[:count, :count]
        expected = np.sqrt(np.diag(np.linalg.inv(a.T @ np.linalg.solve(c, a) + np.eye(3)/100)))
        np.testing.assert_allclose(list(point["sigma"].values()), expected, rtol=1e-12)
    data.arrays["design"][3:] = (np.eye(3) * 99).tolist()
    assert eop_information_curve(data)["curve"][1] == result["curve"][1]


def test_record_order_and_prior_only_threshold():
    data = correlated_data()
    expected = eop_information_curve(data)
    order = [3, 0, 4, 1, 5, 2]
    data.records = [data.records[i] for i in order]
    data.arrays["design"] = np.asarray(data.arrays["design"])[order].tolist()
    data.arrays["covariance"] = np.asarray(data.arrays["covariance"])[np.ix_(order, order)].tolist()
    assert eop_information_curve(data) == expected
    data.scenario.config["science"]["eop_sigma_thresholds"] = {key: 11. for key in expected["thresholds"]}
    result = eop_information_curve(data)
    assert result["prior_alone"] and result["time_to_threshold_s"] == 0.


def test_execution_metrics_exclude_failed_scans_and_do_not_double_count_stations():
    from mission_planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate, TwinRunResult
    intent = demo_intent(scan_count=2)
    intent.scenario.horizon_s = 200.
    actions = [Action(name=f"scan-{i}", goal_id=f"scan-{i}", target_id=f"source-{i}", kind="science_scan",
        start_s=50.+100*i, duration_s=25., resources=["A","B","C"]) for i in range(2)]
    plan = ScheduleCandidate(name="fixture", scenario=intent.scenario, goals=intent.goals, actions=actions)
    execution = TwinRunResult(name="fixture", schedule=plan, success=False, executed_actions=actions[:1],
        feedback=DynamicConstraintFeedback(name="fixture"), telemetry=[
            {"action_id":"scan-0", "slew_start_s":0., "slew_duration_s":10.},
            {"action_id":"scan-0", "slew_start_s":0., "slew_duration_s":20.}])
    result = observation_speed(execution, [{"scan_id":"scan-0"}]*3)
    assert result["successful_scans"] == 1 and result["successful_baseline_delays"] == 3
    assert result["science_duty_cycle"] == .125 and result["idle_fraction"] == .775
    assert result["mean_slew_time_s"] == 20. and result["median_source_switch_interval_s"] is None
    assert result["observations_target_fraction"] == pytest.approx(432. / 1400.)
    before = execution.schedule.to_dict()
    execution.schedule.scenario.config['observation_unit'] = 'baseline_delay'
    result = observation_speed(execution, [{"scan_id":"scan-0"}]*3)
    assert result['observations_target_fraction'] == pytest.approx(1296. / 1400.)
    execution.schedule.scenario.config['target_observations_per_day'] = 1.
    assert observation_speed(execution, [{"scan_id":"scan-0"}]*3)['observations_target_fraction'] == 1296.
    assert execution.schedule.actions == plan.actions
    execution.schedule.scenario.config['observation_unit'] = 'network_scan'
    execution.schedule.scenario.config['target_observations_per_day'] = 1400
    assert execution.schedule.to_dict() == before


def test_observation_target_is_optional_and_never_a_hard_quota():
    from types import SimpleNamespace as NS
    from mission_planner.plugins.science.antenna.antenna_metrics import observation_target
    assert observation_target({}) == (None, None)
    scene = NS(horizon_s=86400., config={'target_observations_per_day': 1., 'observation_unit': 'baseline_delay'})
    twin = NS(schedule=NS(scenario=scene, actions=[]), executed_actions=[], telemetry=[])
    assert observation_speed(twin, [])['observations_target_fraction'] == 0.
    scene.config = {}
    assert observation_speed(twin, [])['observations_target_fraction'] is None


@pytest.mark.parametrize('config', [
    {'target_observations_per_day': 1400}, {'observation_unit': 'baseline_delay'},
    {'target_observations_per_day': 1400, 'observation_unit': 'unknown'},
    {'target_observations_per_day': 0, 'observation_unit': 'network_scan'},
    {'target_observations_per_day': float('nan'), 'observation_unit': 'network_scan'},
    {'target_observations_per_day': True, 'observation_unit': 'network_scan'},
    {'daily_scan_target': 1400, 'daily_scan_target_unit': 'network_scans'},
])
def test_invalid_or_old_target_cannot_silently_select_a_different_observation(config):
    from types import SimpleNamespace as NS
    from mission_planner.errors import PlannerError
    from mission_planner.plugins.science.antenna.antenna_metrics import observation_target
    from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    with pytest.raises(PlannerError, match='OBSERVATION_TARGET_INVALID'):
        observation_target(config)
    with pytest.raises(PlannerError, match='OBSERVATION_TARGET_INVALID'):
        configured = {**config, 'science': {'delay_model': {'engine': 'ariadna'}}}
        EopObservationEngine().generate(NS(schedule=NS(scenario=NS(config=configured))))


@pytest.mark.parametrize("externalized", [False, True])
def test_unreached_selected_time_objective_excludes_candidate_without_fake_penalty(tmp_path, externalized):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from astrometry.ariadna_cases import scientific_intent
    intent = scientific_intent(scan_count=3)
    intent.scenario.config["science"]["eop_sigma_thresholds"] = {
        "sigma_xp_rad": 1e-30, "sigma_yp_rad": 1e-30, "sigma_ut1_s": 1e-30}
    intent.scenario.config["objectives"] = [{"name":"arrival", "source":"science",
        "metric":"time_to_eop_information_threshold_s", "direction":"min", "unit":"s"}]
    from mission_planner.storage import ProjectStore
    store = ProjectStore(tmp_path) if externalized else None
    project = store.create("threshold-test") if store else MissionProject(name="threshold-test")
    planner = MissionPlanner(project,
        artifact_store=store,
        payload_threshold_bytes=1 if externalized else 1_000_000)
    result = planner.evaluate(intent)
    assert not result.feasible and result.schedule.status == "FEASIBLE" and result.twin.success
    assert not result.objectives and result.provenance["feasibility_reason"] == "EOP_INFORMATION_THRESHOLD_NOT_REACHED"
