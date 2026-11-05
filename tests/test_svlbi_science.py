"""Аналитические пределы visibility, спектр и восстановление полного DFT grid."""

import math

import numpy as np
import pytest

from mission_planner.domain import SyntheticDataset
from mission_planner.plugins.science.svlbi import (VisibilityScienceEngine, averaged_operator,
                                                  baseline_noise_jy, image_grid, spectral_factors)
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.plugins.science.svlbi_image_metrics import image_fidelity


def sky():
    """Несимметричное положительное изображение с явным плоским спектром."""
    return {"image_jy_per_pixel": [[.1, .2, .1], [.3, 1., .4], [.1, .2, .05]],
            "pixel_direction_cosine": 1e-8, "max_dense_pixels": 100,
            "reference_frequency_hz": 100e9, "spectral_index": 0.}


def test_baseline_radiometer_and_explicit_spectral_scaling():
    """Радиометрическое τ^-1/2 и известная степенная зависимость, без band heuristics."""
    sigma = baseline_noise_jy(1000., 4000., 2e9, 10., .8)
    assert sigma == pytest.approx(2000. / (.8 * math.sqrt(40e9)))
    assert baseline_noise_jy(1000., 4000., 2e9, 20., .8) == pytest.approx(sigma / math.sqrt(2))
    model = sky() | {"spectral_index": -1.}
    factors = spectral_factors(model, [100e9, 200e9])
    np.testing.assert_allclose(factors[0], 1.)
    np.testing.assert_allclose(factors[1], .5)


def test_zero_baseline_flux_and_bandwidth_average():
    """Нулевая база даёт полный интегральный flux с усреднением заданного спектра."""
    model = sky() | {"spectral_index": 1.}
    image, directions = image_grid(model)
    arrays = {"uvw_quadrature_lambda": [[[0., 0., 0.], [0., 0., 0.]]],
              "frequency_quadrature_hz": [[50e9, 150e9]], "quadrature_weights": [[.5, .5]],
              "directions": directions.tolist()}
    operator = averaged_operator(arrays, model)
    assert (operator @ image.ravel())[0] == pytest.approx(image.sum())


def test_positive_gls_reconstructs_complete_noiseless_dft():
    """Полный 3×3 Fourier grid идентифицирует девять яркостей; SSIM считается по image."""
    model = sky()
    image, directions = image_grid(model)
    delta = model["pixel_direction_cosine"]
    coordinates = np.array([[u / (3 * delta), v / (3 * delta), 0.] for u in (-1, 0, 1) for v in (-1, 0, 1)])
    arrays = {"uvw_lambda": coordinates.tolist(), "uvw_quadrature_lambda": coordinates[:, None, :].tolist(),
              "frequency_quadrature_hz": [[100e9]] * 9, "quadrature_weights": [[1.]] * 9,
              "directions": directions.tolist(), "truth_image": image.tolist(),
              "covariance_jy2": np.eye(18).tolist()}
    vis = averaged_operator(arrays, model) @ image.ravel()
    arrays.update(observed_real=vis.real.tolist(), observed_imag=vis.imag.tolist())
    scenario = demo_intent(exposure_s=3, scan_count=1).scenario
    scenario.scenario = "svlbi"
    scenario.config["science"] = {"sky_model": model, "reconstruction": {"ridge_precision_jy_minus2": 0., "tolerance": 1e-12, "max_iterations": 100}}
    data = SyntheticDataset(name="exact", scenario=scenario, schedule_hash="fixture", arrays=arrays, records=[{}] * 9)
    result = VisibilityScienceEngine().infer(data)
    assert result.metric_units["image_nrmse"] == "1"
    assert result.metric_units["weighted_residual_chi2"] == "1"
    assert result.metrics["identifiable"] and result.metrics["fisher_rank"] == 9
    assert result.metrics["reconstruction_converged"]
    assert result.metrics["image_nrmse"] < 1e-12
    assert result.metrics["image_ssim"] == pytest.approx(1.)
    assert result.metrics['image_peak_normalized_rmse'] < 1e-12
    assert result.metric_units['image_fidelity'] == result.metric_units['image_peak_normalized_rmse'] == '1'
    assert result.inference['image_fidelity_definition']['normalization'] == 'none'
    np.testing.assert_allclose(result.inference["reconstructed_image"], image, atol=1e-12)


@pytest.mark.parametrize('scale', [1., 1e-200, 1e200])
def test_fidelity_uses_reference_peak_and_preserves_flux_error(scale):
    # Один неверный пиксель из четырёх: RMS=.5, reference peak=4, F=8.
    reference = np.array([[1., 2.], [3., 4.]]) * scale
    image = np.array([[1., 2.], [3., 3.]]) * scale
    result = image_fidelity(reference, image)
    assert result['value'] == pytest.approx(8.)
    assert result['inverse'] == pytest.approx(.125)
    assert result['status'] == 'finite' and result['normalization'] == 'none'
    # Совпадающая форма с удвоенным потоком не является идеальным изображением.
    doubled = image_fidelity(reference, 2 * reference)
    assert doubled['value'] == pytest.approx(4. / math.sqrt(7.5))
    np.testing.assert_array_equal(reference, np.array([[1., 2.], [3., 4.]]) * scale)


def test_exact_fidelity_has_explicit_infinite_status_and_json_safe_inverse():
    import json
    reference = np.array([[0., 1.], [2., 3.]])
    result = image_fidelity(reference, reference.copy())
    assert result == {'value': None, 'inverse': 0., 'status': 'exact_match_infinite', 'normalization': 'none'}
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize('reference,image', [([], []), ([[0.]], [[1.]]),
    ([[-1., 2.]], [[0., 1.]]), ([[1.]], [[float('nan')]]), ([[float('inf')]], [[1.]]),
    ([[1.]], [[1., 2.]])])
def test_invalid_fidelity_inputs_do_not_create_a_scientific_score(reference, image):
    from mission_planner.errors import PlannerError
    with pytest.raises(PlannerError, match='IMAGE_METRIC_INVALID'):
        image_fidelity(reference, image)
