"""Executed exposure, full covariance, delivery and missing scientific inputs."""

from copy import deepcopy

import numpy as np
import pytest
from tests.planner.spacecraft.test_single_dish_values import execution

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.plugins.parameters import ParameterRegistry
from planner.plugins.science.spacecraft.radiometer import RadiometerObservationEngine
from planner.plugins.science.spacecraft.radiometer import RadiometerScienceEngine
from planner.plugins.science.spacecraft.coverage.delivery import delivered_intervals
from planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage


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
    twin.schedule.snapshot.config["science"] = {"radiometer": configuration()}
    twin.schedule.snapshot.profile.observation = "radiometer_observation"
    twin.schedule.snapshot.profile.science = "radiometer_gls"
    for goal in twin.schedule.goals.get_items():
        goal.parameters["bands"] = ["test-band"]
    for action in [*twin.schedule.actions, *twin.executed_actions]:
        action.parameters["bands"] = ["test-band"]
    return twin


def infer(twin, seed=42):
    dataset = RadiometerObservationEngine().generate(twin, seed=seed)
    return dataset, RadiometerScienceEngine().infer(dataset)


def test_executed_partial_exposure_changes_physical_precision_not_priority(monkeypatch):
    from planner.plugins.science.spacecraft import spacecraft
    def forbidden(*args, **kwargs):
        pytest.fail("Радиометру не нужен промежуточный набор proxy")
    monkeypatch.setattr(spacecraft, "SyntheticDataset", forbidden)
    twin = twin_fixture(); original = twin.to_dict()
    data, result = infer(twin)
    assert [(row["band"], row["usable_intervals_s"]) for row in data.records] == [
        ("test-band", [[0., 4.]]), ("test-band", [[4., 6.]])]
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
    twin.schedule.snapshot.config["science"]["radiometer"]["noise"] = {"type": "additive_covariance", "source_ref": "shared additive offset fixture",
        "unit": "Jy2", "observation_keys": [{"action_id": "g0", "band": "test-band"}, {"action_id": "g1", "band": "test-band"}],
        "covariance": [[4., 4.], [4., 4.]]}
    data, result = infer(twin)
    assert data.arrays["covariance"][0][1] == 4.
    assert result.inference["covariance"][0][0] == pytest.approx(4. + 1 / 6.)
    assert result.metrics["worst_flux_sigma_jy"] > 2.


def test_unknown_instrument_or_source_is_not_zero_noise_or_zero_flux():
    for parameter in ("sefd", "flux"):
        twin = twin_fixture()
        config = twin.schedule.snapshot.config["science"]["radiometer"]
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
    twin.schedule.snapshot.config["science"]["radiometer"]["data_location"] = "ground"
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
    twin.schedule.snapshot.config["science"]["radiometer"]["memory_budget_bytes"] = 1
    monkeypatch.setattr("planner.plugins.science.spacecraft.radiometer.gaussian_sample",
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




def test_ground_delivery_does_not_relax_all_or_nothing_goal():
    twin = twin_fixture()
    twin.schedule.snapshot.config["science"]["radiometer"]["data_location"] = "ground"
    action = twin.executed_actions[0]
    action.parameters["recording_streams"] = [{"band": "test-band", "group_fractions": [1.]}]
    lineage = StorageLineage([0.], delivery_clock={'status': 'VALID', 'latency_s': 0., 'receiver_id': 'earth-fixture'})
    lineage.append(0, 0., 4., [(action.name, "test-band", 10.)])
    lineage.consume(0, 20., timing={'start_s': 4., 'end_s': 6., 'initial_bytes': 40., 'production_bytes_s': 0., 'service_bytes_s': 10.})
    twin.final_state = {"resources": lineage.snapshot()}
    data, _ = infer(twin)
    assert not data.records
    assert data.arrays["excluded"][0]["reason"] == "partial_data_disallowed_at_declared_location"


def on_off_fixture():
    twin = twin_fixture()
    config = twin.schedule.snapshot.config['science']['radiometer']
    records = config['parameter_registry']['parameters']
    flux = next(r for r in records if r['parameter_id'] == 'flux')
    records.append({**flux, 'parameter_id': 'reference_flux', 'value': 2.})
    config['sources'].append({'target_id':'reference','band':'test-band','flux_parameter':'reference_flux'})
    config['on_off_pairs'] = [{'on_goal':g,'off_goal':'g2','band':'test-band'} for g in ('g0','g1')]
    for goal in twin.schedule.goals.get_items():
        if goal.name == 'g2':
            goal.target_id = 'reference'
    for a in [*twin.schedule.actions, *twin.executed_actions]:
        if a.goal_id == 'g2':
            a.target_id = 'reference'
            a.duration_s = 4.
    return twin


def test_shared_off_reuses_one_draw_and_propagates_joint_covariance():
    twin = on_off_fixture()
    config = twin.schedule.snapshot.config['science']['radiometer']
    # A common additive calibration fluctuation cancels in each difference.
    config['noise'] = {'type':'additive_covariance','source_ref':'common offset','unit':'Jy2',
        'observation_keys':[{'action_id':g,'band':'test-band'} for g in ('g0','g1','g2')], 'covariance':[[4.]*3 for _ in range(3)]}
    data, result = infer(twin)
    raw = data.arrays['raw_observations']
    matrix = np.array([[1., 0., -1.], [0., 1., -1.]])
    samples = np.array([r['flux_measurement_jy'] for r in raw['records']])
    assert data.arrays['design'] == [[1.], [1.]] and data.arrays['parameter_scales'] == [1.]
    assert data.arrays['measurements'] == [row['flux_measurement_jy'] for row in data.records]
    np.testing.assert_allclose(data.arrays['measurements'], matrix @ samples, atol=1e-14)
    np.testing.assert_allclose(data.arrays['covariance'], matrix @ raw['covariance'] @ matrix.T)
    np.testing.assert_allclose(data.arrays['covariance'], [[.5,.25],[.25,.75]])
    expected = (4*samples[0]+2*samples[1])/6-samples[2]
    assert result.inference['estimate'] == pytest.approx([expected])
    assert result.inference['formal_sigma_jy'] == pytest.approx([np.sqrt(1/6+1/4)])
    assert result.inference['truth'] == [3.] and result.inference['observable'] == 'on_minus_off_flux_density'
    assert all(r['reference_observation_id']=='g2' and r['reference_exposure_s']==4. for r in data.records)


def test_missing_reference_excludes_both_differences():
    twin = on_off_fixture()
    twin.executed_actions = [a for a in twin.executed_actions if a.goal_id != 'g2']
    data, result = infer(twin)
    assert data.records == [] and len(data.arrays['raw_observations']['records']) == 2
    assert [p['reason'] for p in data.arrays['excluded']] == ['off_unavailable']*2
    assert result.metrics['rank'] == 0 and result.metrics['worst_flux_sigma_jy'] is None


@pytest.mark.parametrize('other', ['g0', 'g1', 'missing-goal'])
def test_reference_must_be_declared_and_separate_from_on(other):
    twin = on_off_fixture()
    twin.schedule.snapshot.config['science']['radiometer']['on_off_pairs'][0]['off_goal'] = other
    with pytest.raises(PlannerError, match='RADIOMETER_CONFIG_INVALID'):
        infer(twin)
