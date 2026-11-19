"""Small full-covariance EOP/nuisance systems, independent reference and error checks."""

from copy import deepcopy

import numpy as np
import pytest
from tests.planner.antenna.test_antenna_science_plots import linear_data

from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine


def confounded_data():
    data = linear_data()
    design = np.tile(np.eye(3), (2, 1))
    design = np.column_stack((design, design[:, 0]))
    data.arrays.update(design=design.tolist(), residual=(design @ [1., 2., 3., 4.]).tolist(),
        truth_scaled=[1., 2., 3., 4.], parameter_scales=[1e-9, 2e-9, 1e-4, 1e-9],
        parameter_names=['xp_rad', 'yp_rad', 'ut1_s', 'clock_offset:A'])
    data.scenario.config['science'].pop('prior_covariance_scaled')
    data.scenario.config['science']['prior_precision_scaled'] = np.diag([0., 0., 0., 1.]).tolist()
    return data


def test_eop_reports_data_rank_prior_information_bias_and_sampling_error_separately():
    data = confounded_data(); original = data.to_dict()
    result = FisherScienceEngine().infer(data)
    assert result.metrics['data_rank'] == 3 and result.metrics['posterior_rank'] == 4
    assert result.metrics['data_identifiable'] is False and result.metrics['posterior_identifiable'] is True
    assert result.metrics['error_xp_rad'] == pytest.approx(4e-9)
    assert result.metrics['sampling_sigma_xp_rad'] < result.metrics['sigma_xp_rad']
    assert result.inference['expected_bias_given_truth'] == pytest.approx([4e-9, 0., 0., -4e-9], abs=1e-16)
    assert result.metrics['reduced_chi_square'] is None
    curve = result.inference['information_accumulation']['curve']
    assert curve[0]['data_rank'] == 0 and curve[0]['posterior_rank'] == 1 and curve[0]['sigma'] is None
    assert curve[-1]['data_rank'] == 3 and curve[-1]['posterior_rank'] == 4
    assert curve[-1]['sigma']['sigma_xp_rad'] == pytest.approx(result.metrics['sigma_xp_rad'])
    assert data.to_dict() == original


def test_eop_matches_independent_augmented_normal_reference_on_well_conditioned_input():
    data = confounded_data()
    data.scenario.config['science']['prior_mean_scaled'] = [0., 0., 0., 1.]
    result = FisherScienceEngine().infer(data)
    design, noise = np.asarray(data.arrays['design']), np.asarray(data.arrays['covariance'])
    prior = np.asarray(data.scenario.config['science']['prior_precision_scaled'])
    covariance = np.linalg.inv(design.T @ np.linalg.solve(noise, design) + prior)
    mean = np.asarray(data.scenario.config['science']['prior_mean_scaled'])
    estimate = covariance @ (design.T @ np.linalg.solve(noise, data.arrays['residual']) + prior @ mean)
    scales = np.asarray(data.arrays['parameter_scales'])
    assert result.inference['estimate'] == pytest.approx(estimate * scales, abs=1e-16)
    assert np.asarray(result.inference['covariance']) == pytest.approx(covariance * scales[:, None] * scales[None, :], rel=1e-12, abs=1e-28)
    assert result.metrics['error_xp_rad'] == pytest.approx(3e-9)


def test_removing_the_prior_retains_unidentifiable_eop_without_pseudoinverse():
    data = confounded_data(); del data.scenario.config['science']['prior_precision_scaled']
    result = FisherScienceEngine().infer(data)
    assert result.metrics['identifiable'] is False
    assert result.metrics['data_rank'] == result.metrics['posterior_rank'] == 3
    assert result.inference['estimate'] is result.inference['covariance'] is None
    assert result.inference['status'] == 'UNKNOWN'


def test_truth_is_only_used_for_error_reporting_not_for_estimation():
    data = confounded_data(); engine = FisherScienceEngine()
    first = engine.infer(data)
    data.arrays['truth_scaled'] = [99., 98., 97., 96.]
    changed = engine.infer(data)
    for key in ('estimate', 'covariance', 'sampling_covariance'):
        assert changed.inference[key] == first.inference[key]
    data.arrays['truth_scaled'] = None
    unlabelled = engine.infer(data)
    assert unlabelled.inference['estimate'] == first.inference['estimate']
    assert unlabelled.metrics['error_xp_rad'] is unlabelled.inference['expected_mse_given_truth'] is None


def test_prefix_qr_matches_reordered_correlated_data_and_never_uses_future_rows():
    data = confounded_data(); engine = FisherScienceEngine()
    first = engine.infer(data)
    permutation = [3, 0, 4, 1, 5, 2]
    reordered = deepcopy(data)
    reordered.records = [data.records[i] for i in permutation]
    for field in ('design', 'residual'):
        reordered.arrays[field] = np.asarray(data.arrays[field])[permutation].tolist()
    reordered.arrays['covariance'] = np.asarray(data.arrays['covariance'])[np.ix_(permutation, permutation)].tolist()
    result = engine.infer(reordered)
    assert result.metrics['sigma_xp_rad'] == pytest.approx(first.metrics['sigma_xp_rad'])
    assert result.inference['information_accumulation'] == first.inference['information_accumulation']
    data.arrays['design'][3:] = (np.asarray(data.arrays['design'])[3:] * 100).tolist()
    assert engine.infer(data).inference['information_accumulation']['curve'][1] == first.inference['information_accumulation']['curve'][1]
