"""Independent Gaussian posterior, fixed-truth error, scaling and rank controls."""

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.linear_gaussian import linear_gaussian_estimate


def solve(design, values, covariance, **options):
    return linear_gaussian_estimate(design, values, covariance,
        parameter_scales=options.pop('parameter_scales', np.ones(np.asarray(design).shape[1])), rank_rtol=1e-12, **options)


def test_scalar_prior_has_distinct_posterior_and_repeated_noise_variance():
    result = solve([[1.]], [4.], [[1.]], prior_covariance=[[1.]])
    assert result['estimate'] == pytest.approx([2.])
    assert result['covariance'][0][0] == pytest.approx(.5)
    assert result['sampling_covariance'][0][0] == pytest.approx(.25)
    assert result['resolution_scaled'][0][0] == pytest.approx(.5)
    assert result['chi_square'] == pytest.approx(4.) and result['prior_penalty'] == pytest.approx(4.)
    assert result['data_dof'] == 0 and result['dof'] is result['reduced_chi_square'] is None
    samples = 4. + np.random.default_rng(31).standard_normal(512)
    estimates = [solve([[1.]], [value], [[1.]], prior_covariance=[[1.]])['estimate'][0] for value in samples]
    assert np.mean(estimates) - 4. == pytest.approx(-2., abs=.08)
    assert np.var(estimates, ddof=1) == pytest.approx(.25, rel=.2)


def test_partial_prior_resolves_posterior_without_claiming_data_identification():
    result = solve([[1., 1.]], [2.], [[1.]], prior_precision=[[0., 0.], [0., 1.]])
    assert result['data_rank'] == 1 and not result['data_identifiable']
    assert result['posterior_rank'] == 2 and result['identifiable']
    assert result['estimate'] == pytest.approx([2., 0.], abs=1e-14)
    assert np.asarray(result['covariance']) == pytest.approx(np.array([[2., -1.], [-1., 1.]]))
    assert np.asarray(result['sampling_covariance']) == pytest.approx(np.array([[1., 0.], [0., 0.]]), abs=1e-14)
    no_information = solve([[1., 1.]], [2.], [[1.]], prior_precision=np.zeros((2, 2)))
    assert no_information['estimate'] is None and no_information['data_condition_scaled'] is None


def test_full_correlated_reference_and_parameter_unit_rescaling():
    design = np.array([[1., 1.], [2., -1.], [0., 2.]])
    noise = np.array([[2., .3, .2], [.3, 3., .4], [.2, .4, 1.]])
    prior = np.array([[4., 1.], [1., 9.]])
    values, mean = np.array([2., 3., -1.]), np.array([.4, -.2])
    precision = np.linalg.inv(prior)
    expected_cov = np.linalg.inv(design.T @ np.linalg.solve(noise, design) + precision)
    expected = expected_cov @ (design.T @ np.linalg.solve(noise, values) + precision @ mean)
    base = solve(design, values, noise, prior_covariance=prior, prior_mean=mean)
    assert np.asarray(base['covariance']) == pytest.approx(expected_cov)
    assert base['estimate'] == pytest.approx(expected)
    units = np.array([1e6, 1e-6])
    converted = solve(design / units, values, noise, parameter_scales=units,
        prior_precision=precision / units[:, None] / units[None, :], prior_mean=mean * units)
    assert np.asarray(converted['estimate']) / units == pytest.approx(expected)
    assert np.asarray(converted['covariance']) / units[:, None] / units[None, :] == pytest.approx(expected_cov)


def test_nearly_collinear_design_uses_whitened_rank_not_rounded_normal_equations():
    epsilon = 1e-6
    design = np.array([[1., 1.], [1., 1. + epsilon], [1., 1. - epsilon]])
    result = solve(design, design @ [2., 3.], np.eye(3))
    assert result['data_identifiable'] and result['estimate'] == pytest.approx([2., 3.], abs=1e-8)
    assert result['covariance'][1][1] == pytest.approx(1 / (2 * epsilon**2), rel=1e-8)


@pytest.mark.parametrize('options', [
    {'prior_covariance': [[1.]], 'prior_precision': [[1.]]},
    {'prior_mean': [1.]}, {'prior_covariance': [[-1.]]}, {'prior_precision': [[-1.]]},
    {'prior_covariance': [[1.]], 'prior_mean': [float('nan')]},
])
def test_invalid_prior_is_not_a_hidden_regularizer(options):
    with pytest.raises(PlannerError, match='ESTIMATOR_PRIOR_INVALID'):
        solve([[1.]], [1.], [[1.]], **options)


def test_no_measurements_still_do_not_produce_an_estimate_from_the_prior():
    result = solve(np.empty((0, 2)), [], [], prior_covariance=np.eye(2))
    assert result['status'] == 'UNKNOWN' and result['estimate'] is None
    assert result['data_rank'] == 0 and result['reason'] == 'no_observations'


def test_dense_semidefinite_precision_cannot_create_roundoff_only_prior_modes():
    result = solve(np.zeros((1, 3)), [0.], [[1.]], prior_precision=np.ones((3, 3)))
    assert result['prior_rank'] == result['posterior_rank'] == 1
    assert not result['identifiable'] and result['covariance'] is None
