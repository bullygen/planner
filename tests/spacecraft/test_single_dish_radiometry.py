"""Executed exposure, full covariance, delivery and missing scientific inputs."""

from copy import deepcopy

import numpy as np
import pytest
from spacecraft.test_single_dish_values import execution

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRegistry
from mission_planner.plugins.science.spacecraft.radiometer import RadiometerObservationEngine
from mission_planner.plugins.science.spacecraft.radiometer import RadiometerScienceEngine
from mission_planner.plugins.science.spacecraft.spacecraft_delivery import delivered_intervals
from mission_planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage


def configuration():
    definitions = [("sefd", "flux_density", "Jy", 1000.), ("bandwidth", "frequency", "Hz", 1e6),
                   ("polarizations", "count", "1", 1), ("efficiency", "dimensionless", "1", 1.),
                   ("flux", "flux_density", "Jy", 5.)]
    registry = ParameterRegistry.from_dict({"schema_version": "parameter-registry-1.0", "registry_id": "radiometer-fixture",
        "configuration_id": "literal-instrument", "revision": 1, "model_fidelity": "parameter_only", "validity_scope": "structural",
        "parameters": [{"parameter_id": key, "label": key, "quantity": quantity, "unit": unit, "value": value,
            "parameter_bounds": None, "source_kind": "synthetic", "calibration_status": "not_calibrated",
            "coverage": ["literal-instrument"], "model_assumptions": ["Analytical test, no mission values"],
            "source_url_or_ref": "literal-fixture", "retrieval_date": "2026-10-27", "unknown_reason": None}
            for key, quantity, unit, value in definitions]})
    return {"schema_version": "single-dish-radiometry-1.0", "parameter_registry": registry.to_dict(),
        "receivers": {"test-band": {key: key for key in ("sefd", "bandwidth", "polarizations", "efficiency")}},
        "sources": [{"target_id": "source", "band": "test-band", "flux_parameter": "flux"}],
        "data_location": "acquired", "noise": {"type": "independent", "source_ref": "explicit independence assumption"},
        "rank_rtol": 1e-12,
        "measurement_assumptions": "unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point"}


def twin_fixture():
    twin = execution()
    twin.schedule.scenario.config["science"] = {"radiometer": configuration()}
    twin.schedule.scenario.profile.observation = "radiometer_observation"
    twin.schedule.scenario.profile.science = "radiometer_gls"
    for goal in twin.schedule.goals.get_items():
        goal.parameters["bands"] = ["test-band"]
    for action in [*twin.schedule.actions, *twin.executed_actions]:
        action.parameters["bands"] = ["test-band"]
    return twin


def infer(twin, seed=42):
    dataset = RadiometerObservationEngine().generate(twin, seed=seed)
    return dataset, RadiometerScienceEngine().infer(dataset)


def test_executed_partial_exposure_changes_physical_precision_not_priority():
    twin = twin_fixture(); original = twin.to_dict()
    data, result = infer(twin)
    assert len(data.records) == 2  # 4s whole + 2s explicitly permitted partial.
    assert result.metrics["worst_flux_sigma_jy"] == pytest.approx(1 / np.sqrt(6.))
    assert result.metrics["minimum_expected_snr"] == pytest.approx(5. * np.sqrt(6.))
    assert result.inference["fisher"][0][0] == pytest.approx(6.)
    assert result.inference["dof"] == 1
    assert result.provenance["demonstration"] and not result.provenance["hardware_certified"]
    assert "science_completion" not in result.metrics and "scientific_value" not in result.metrics
    assert twin.to_dict() == original
    for goal in twin.schedule.goals.get_items():
        goal.priority = 1e6
        goal.parameters["scientific_value"] = 1e12
    altered, repeat = infer(twin)
    assert altered.records == data.records and repeat.metrics == result.metrics


def test_full_calibration_covariance_retains_shared_error_floor():
    twin = twin_fixture()
    twin.schedule.scenario.config["science"]["radiometer"]["noise"] = {"type": "additive_covariance", "source_ref": "shared additive offset fixture",
        "unit": "Jy2", "observation_keys": [{"action_id": "g0", "band": "test-band"}, {"action_id": "g1", "band": "test-band"}],
        "covariance": [[4., 4.], [4., 4.]]}
    data, result = infer(twin)
    assert data.arrays["covariance"][0][1] == 4.
    assert result.inference["covariance"][0][0] == pytest.approx(4. + 1 / 6.)
    assert result.metrics["worst_flux_sigma_jy"] > 2.


def test_unknown_instrument_or_source_is_not_zero_noise_or_zero_flux():
    for parameter in ("sefd", "flux"):
        twin = twin_fixture()
        config = twin.schedule.scenario.config["science"]["radiometer"]
        raw = deepcopy(config["parameter_registry"])
        row = next(row for row in raw["parameters"] if row["parameter_id"] == parameter)
        row.update(value=None, source_kind="unknown", source_url_or_ref=None, unknown_reason="Unavailable instrument value")
        config["parameter_registry"] = ParameterRegistry.from_dict(raw).to_dict()
        data, result = infer(twin)
        assert not data.records and not result.metrics["identifiable"]
        assert result.metrics["worst_flux_sigma_jy"] is result.metrics["flux_rmse_jy"] is None
        assert data.provenance["observation_assessment"]["success"] is None


def test_ground_scope_requires_fifo_receipt_and_respects_partial_contract():
    twin = twin_fixture()
    twin.schedule.scenario.config["science"]["radiometer"]["data_location"] = "ground"
    data, result = infer(twin)
    assert not data.records and not result.metrics["identifiable"]
    assert all(row["reason"] == "delivery_lineage_unavailable" for row in data.arrays["excluded"][:2])
    lineage = StorageLineage([0., 0.], delivery_clock={'status': 'VALID', 'latency_s': 0., 'receiver_id': 'earth-fixture'})
    for action in twin.executed_actions:
        action.parameters["recording_streams"] = [{"band": "test-band", "group_fractions": [.5, .5]}]
    for group in (0, 1):
        lineage.append(group, 0., 4., [("g0", "test-band", 10.)])
        lineage.append(group, 4., 6., [("g1", "test-band", 10.)])
    timing = {'start_s': 0., 'end_s': 6., 'initial_bytes': 0., 'production_bytes_s': 10., 'service_bytes_s': 10.}
    lineage.consume(0, 60., timing=timing)
    lineage.consume(1, 50., timing=timing)  # All of g0, only 1s of g1; both stripes required.
    twin.final_state = {"resources": lineage.snapshot()}
    data, result = infer(twin)
    assert [row["exposure_s"] for row in data.records] == [4., 1.]
    assert result.inference["fisher"][0][0] == pytest.approx(5.)
    # Later destruction of the buffer cannot retract data already delivered.
    lineage.fail([1]); twin.final_state = {"resources": lineage.snapshot()}
    _, after = infer(twin)
    assert after.inference["fisher"][0][0] == pytest.approx(5.)


def test_initial_unidentified_bytes_and_one_stripe_cannot_be_science():
    twin = twin_fixture(); action = twin.executed_actions[0]
    action.parameters["recording_streams"] = [{"band": "test-band", "group_fractions": [.5, .5]}]
    lineage = StorageLineage([100., 0.], delivery_clock={'status': 'VALID', 'latency_s': 0., 'receiver_id': 'earth-fixture'})
    lineage.append(0, 0., 4., [(action.name, "test-band", 10.)])
    lineage.append(1, 0., 4., [(action.name, "test-band", 10.)])
    lineage.consume(0, 100.)
    lineage.consume(1, 40., timing={'start_s': 0., 'end_s': 4., 'initial_bytes': 0., 'production_bytes_s': 10., 'service_bytes_s': 10.})
    twin.final_state = {"resources": lineage.snapshot()}
    assert delivered_intervals(twin, action, "test-band") == []
    lineage.consume(0, 20., timing={'start_s': 10., 'end_s': 12., 'initial_bytes': 40., 'production_bytes_s': 0., 'service_bytes_s': 10.})
    twin.final_state = {"resources": lineage.snapshot()}
    assert delivered_intervals(twin, action, "test-band") == [[0., 2.]]


def test_model_and_dataset_hashes_prevent_accidental_posthoc_change():
    data, _ = infer(twin_fixture())
    data.arrays["covariance"][0][0] /= 10
    with pytest.raises(PlannerError, match="SCIENCE_DATA_CHANGED"):
        RadiometerScienceEngine().infer(data)


def test_memory_rejection_precedes_covariance_and_random_draws(monkeypatch):
    twin = twin_fixture()
    twin.schedule.scenario.config["science"]["radiometer"]["memory_budget_bytes"] = 1
    monkeypatch.setattr("mission_planner.plugins.science.spacecraft.radiometer.gaussian_sample",
                        lambda *args: pytest.fail("No sampling before memory admission"))
    with pytest.raises(PlannerError, match="SCIENCE_MEMORY_BUDGET"):
        RadiometerObservationEngine().generate(twin)


def test_public_msb_synthesis_and_inference_select_registered_model():
    planner = MissionPlanner(MissionProject(name="radiometry"))
    twin = twin_fixture(); planner.project.add_item(twin)
    dataset = planner.synthesize(twin, seed=17)
    result = planner.infer(dataset)
    assert result.metrics["identifiable"] and result.metric_units["worst_flux_sigma_jy"] == "Jy"
    assert result.provenance["training_labels"]["metrics"]["worst_flux_sigma_jy"]["label_kind"] == "fast_estimate"
    assert result.provenance["training_labels"]["quality"]["flux_errors_jy"]["label_kind"] == "validated_science_outcome"


def test_independent_synthetic_noise_ensemble_matches_formal_variance():
    twin = twin_fixture()
    estimates = [infer(twin, seed)[1].inference["estimate"][0] for seed in range(96)]
    assert np.mean(estimates) == pytest.approx(5., abs=.15)
    assert np.var(estimates, ddof=1) == pytest.approx(1 / 6., rel=.35)


def test_mission_delegate_does_not_promote_unknown_delivery_to_success(monkeypatch):
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
    twin = twin_fixture()
    twin.schedule.scenario.config["science"]["radiometer"]["data_location"] = "ground"
    # The synthetic receipt is deliberately independent of structural checking;
    # this test exercises only aggregation of the delegate's UNKNOWN evidence.
    monkeypatch.setattr("mission_planner.plugins.science.spacecraft.spacecraft_mission.require_checked", lambda plan: None)
    engine = MissionObservationEngine()
    monkeypatch.setattr(engine, "_scopes", lambda actual: iter([(None, actual, RadiometerObservationEngine())]))
    result = engine.generate(twin)
    assert result.provenance["observation_assessment"]["success"] is None


def test_ground_delivery_does_not_relax_all_or_nothing_goal():
    twin = twin_fixture()
    twin.schedule.scenario.config["science"]["radiometer"]["data_location"] = "ground"
    action = twin.executed_actions[0]
    action.parameters["recording_streams"] = [{"band": "test-band", "group_fractions": [1.]}]
    lineage = StorageLineage([0.], delivery_clock={'status': 'VALID', 'latency_s': 0., 'receiver_id': 'earth-fixture'})
    lineage.append(0, 0., 4., [(action.name, "test-band", 10.)])
    lineage.consume(0, 20., timing={'start_s': 4., 'end_s': 6., 'initial_bytes': 40., 'production_bytes_s': 0., 'service_bytes_s': 10.})
    twin.final_state = {"resources": lineage.snapshot()}
    data, _ = infer(twin)
    assert not data.records
    assert data.arrays["excluded"][0]["reason"] == "partial_data_disallowed_at_declared_location"
