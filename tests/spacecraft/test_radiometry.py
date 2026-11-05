"""Analytical radiometer/GLS checks with explicit noise; no mission simulation."""

import math

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.linear_gaussian import linear_gaussian_estimate
from mission_planner.physics.instrumentation.radiometry import radiometer_sigma


def test_radiometer_time_bandwidth_polarizations_and_reference():
    config = dict(sefd_jy=1000., bandwidth_hz=1e6, integration_s=4., polarizations=1, efficiency=.5)
    assert radiometer_sigma(**config) == pytest.approx(1.)
    assert radiometer_sigma(**(config | {"integration_s": 16.})) == pytest.approx(.5)
    assert radiometer_sigma(**(config | {"bandwidth_hz": 4e6})) == pytest.approx(.5)
    assert radiometer_sigma(**(config | {"polarizations": 2})) == pytest.approx(1 / math.sqrt(2))
    assert radiometer_sigma(**config, reference_integration_s=4.) == pytest.approx(math.sqrt(2))


@pytest.mark.parametrize("field,value", [("sefd_jy", None), ("bandwidth_hz", -1), ("integration_s", 0.),
    ("polarizations", True), ("polarizations", 3), ("efficiency", 1.01), ("reference_integration_s", float("nan"))])
def test_unknown_or_unphysical_input_cannot_be_sensitivity(field, value):
    config = dict(sefd_jy=10., bandwidth_hz=1e6, integration_s=4., polarizations=1, efficiency=1.)
    with pytest.raises(PlannerError, match="RADIOMETER_INPUT_INVALID"):
        radiometer_sigma(**(config | {field: value}))


def estimate(design, values, covariance, scales=None):
    return linear_gaussian_estimate(design, values, covariance,
        parameter_scales=scales if scales is not None else [1.] * np.asarray(design).shape[1], rank_rtol=1e-12)


def test_scalar_correlated_noise_has_calibration_floor_not_independent_sum():
    # Independent variance 4 plus a shared additive calibration variance 9.
    covariance = np.eye(4) * 4. + np.ones((4, 4)) * 9.
    result = estimate(np.ones((4, 1)), [3., 5., 7., 9.], covariance)
    assert result["estimate"] == pytest.approx([6.])
    assert result["covariance"][0][0] == pytest.approx(4. / 4 + 9.)
    assert result["fisher"][0][0] == pytest.approx(.1)
    assert result["chi_square"] == pytest.approx(5.) and result["dof"] == 3
    naive = estimate(np.ones((4, 1)), [3., 5., 7., 9.], np.diag(np.diag(covariance)))
    assert naive["covariance"][0][0] < result["covariance"][0][0]


def test_two_parameters_and_unit_scaling_match_closed_form():
    design = [[1., -1.], [1., 0.], [1., 1.]]
    result = estimate(design, [1., 3., 5.], np.eye(3) * 4.)
    assert result["estimate"] == pytest.approx([3., 2.])
    assert np.asarray(result["covariance"]) == pytest.approx(np.diag([4. / 3, 2.]))
    assert result["chi_square"] == pytest.approx(0., abs=1e-27)
    # Second parameter expressed in a unit a million times smaller.
    scaled = estimate(np.asarray(design) * [1., 1e-6], [1., 3., 5.], np.eye(3) * 4., [1., 1e6])
    assert scaled["estimate"] == pytest.approx([3., 2e6])
    assert scaled["covariance"][1][1] == pytest.approx(2e12)
    assert scaled["condition_scaled"] == pytest.approx(result["condition_scaled"])


def test_rank_deficiency_and_missing_observations_do_not_create_a_prior():
    result = estimate([[1., 1.], [2., 2.]], [1., 2.], np.eye(2))
    assert result["rank"] == 1 and result["status"] == "UNKNOWN"
    assert result["estimate"] is result["covariance"] is None
    result = estimate(np.empty((0, 2)), [], [])
    assert result["reason"] == "no_observations"
    result = estimate([[1., 2.]], [2.], [[1.]])
    assert result["rank"] == 1 and not result["identifiable"]


def test_zero_dof_does_not_invent_a_residual_variance():
    result = estimate([[1.]], [5.], [[4.]])
    assert result["identifiable"] and result["covariance"] == [[4.]]
    assert result["dof"] == 0 and result["reduced_chi_square"] is None


def test_nonpositive_covariance_is_rejected():
    with pytest.raises(PlannerError, match="COVARIANCE_INVALID"):
        estimate([[1.], [1.]], [1., 2.], [[1., 2.], [2., 1.]])
