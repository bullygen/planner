"""Linear Gaussian estimation with full known covariance and explicit rank.

No ridge, pseudoinverse covariance or implicit prior. Explicit covariance or
precision of a Gaussian prior is optional. The linear model and its
validity are supplied by the instrument plugin; units live at that boundary.
"""

import math

import numpy as np
from scipy.linalg import solve_triangular

from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.statistics import covariance_matrix


def gaussian_prior_root(parameters, *, covariance=None, precision=None, mean=None):
    """Return W, mu with W.T W equal to the explicitly supplied prior precision.

PSD precision supports a flat prior on selected parameters without a made-up
large covariance. Covariance, when supplied, must be positive definite.
"""
    if covariance is not None and precision is not None or mean is not None and covariance is None and precision is None:
        raise PlannerError('ESTIMATOR_PRIOR_INVALID', 'Задайте covariance либо precision; mean требует явного prior')
    if covariance is None and precision is None:
        return np.empty((0, parameters)), np.zeros(parameters)
    try:
        centre = np.zeros(parameters) if mean is None else np.asarray(mean, dtype=float)
        if centre.shape != (parameters,) or not np.isfinite(centre).all():
            raise ValueError('prior mean')
        if covariance is not None:
            prior = covariance_matrix(covariance, size=parameters, positive_definite=True)
            root = solve_triangular(np.linalg.cholesky(prior), np.eye(parameters), lower=True)
        else:
            prior = covariance_matrix(precision, size=parameters, positive_definite=False)
            diagonal = np.sqrt(np.diag(prior))
            normalizer = np.where(diagonal > 0, diagonal, 1.)
            normalized = prior / normalizer[:, None] / normalizer[None, :]
            eigenvalues, vectors = np.linalg.eigh(normalized)
            cutoff = 8 * np.finfo(float).eps * parameters * max(float(np.max(np.abs(eigenvalues))), np.finfo(float).tiny)
            if eigenvalues[0] < -cutoff:
                raise ValueError('indefinite prior precision')
            # Do not turn a roundoff-positive zero mode into an invented weak
            # prior that could make an otherwise unidentifiable model finite.
            positive = eigenvalues > cutoff
            root = np.sqrt(eigenvalues[positive])[:, None] * vectors[:, positive].T * diagonal
        if not np.isfinite(root).all():
            raise ValueError('prior range')
    except (ValueError, TypeError, OverflowError, np.linalg.LinAlgError, PlannerError) as error:
        raise PlannerError('ESTIMATOR_PRIOR_INVALID', 'Нужны конечный mean и допустимая Gaussian covariance/precision') from error
    return root, centre


def _factor_svd(factor, rank_rtol):
    left, singular, vectors = np.linalg.svd(factor, full_matrices=False)
    rank = int(np.count_nonzero(singular > singular[0] * rank_rtol)) if len(singular) else 0
    condition = float(singular[0] / singular[-1]) if rank == factor.shape[1] else None
    return left, singular, vectors, rank, condition


def root_information(factor, *, rank_rtol):
    """Rank and covariance from a whitened information factor, without normal equations."""
    factor = np.asarray(factor, dtype=float)
    if (factor.ndim != 2 or not factor.shape[1] or not np.isfinite(factor).all()
            or type(rank_rtol) not in (int, float) or not 0 < rank_rtol < 1):
        raise PlannerError('ESTIMATOR_INPUT_INVALID', 'Нужен конечный information factor и rank tolerance')
    try:
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            _, singular, vectors, rank, condition = _factor_svd(factor, rank_rtol)
            covariance = None
            if rank == factor.shape[1]:
                root = vectors.T / singular
                covariance = root @ root.T
    except (np.linalg.LinAlgError, FloatingPointError, ValueError) as error:
        raise PlannerError('ESTIMATOR_NUMERIC_FAILURE', 'Не удалось вычислить covariance information factor') from error
    return rank, condition, covariance


def whitened_gaussian_estimate(design, measurements, *, parameter_scales, rank_rtol,
                             prior_covariance=None, prior_precision=None, prior_mean=None, expected_measurements=None):
    """Solve already whitened equations; rank uses declared parameter scales.

    Known covariance gives a formal parameter covariance even at zero residual
    degrees of freedom. Reduced chi-square is then unavailable. Rank deficiency
    leaves estimates/covariances unavailable unless an explicit prior resolves
    it. Data rank remains separate. With regularization, posterior covariance
    differs from fixed-truth repeated-noise covariance and reduced chi-square
    has no ordinary n-rank interpretation.
    """
    try:
        design, values = np.asarray(design, dtype=float), np.asarray(measurements, dtype=float)
        scales = np.asarray(parameter_scales, dtype=float)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError("ESTIMATOR_INPUT_INVALID", "Нужны численные design, measurements и scales") from error
    if (design.ndim != 2 or design.shape[1] < 1 or values.shape != (design.shape[0],)
            or scales.shape != (design.shape[1],) or not np.isfinite(design).all() or not np.isfinite(values).all()
            or not np.isfinite(scales).all() or np.any(scales <= 0)
            or type(rank_rtol) not in (int, float) or not 0 < rank_rtol < 1):
        raise PlannerError("ESTIMATOR_INPUT_INVALID", "Неверные размеры, масштабы или rank tolerance")
    count, parameters = design.shape
    expectation = None if expected_measurements is None else np.asarray(expected_measurements, dtype=float)
    if expectation is not None and (expectation.shape != values.shape or not np.isfinite(expectation).all()):
        raise PlannerError('ESTIMATOR_INPUT_INVALID', 'Нужен конечный вектор ожидаемых измерений, если он задан')
    prior_root, centre = gaussian_prior_root(parameters, covariance=prior_covariance, precision=prior_precision, mean=prior_mean)
    prior_used = bool(len(prior_root))
    empty = {"status": "UNKNOWN", "identifiable": False, "observations": count, "parameters": parameters,
             "rank": 0, "dof": count, "condition_scaled": None, "estimate": None, "covariance": None,
             "fisher": None, "residuals_whitened": None, "chi_square": None, "reduced_chi_square": None,
             "rank_rtol": rank_rtol, "parameter_scales": scales.tolist(), "reason": "no_observations",
             "data_rank": 0, "data_identifiable": False, "data_condition_scaled": None, "data_dof": count,
             "prior_explicit": prior_covariance is not None or prior_precision is not None,
             "prior_used": prior_used, "prior_rank": len(prior_root), "prior_mean": centre.tolist() if prior_used else None,
             "posterior_rank": None, "sampling_covariance": None, "resolution_scaled": None,
             "expected_estimate": None,
             "singular_values_scaled": [], "data_singular_values_scaled": [],
             "fisher_data": None, "fisher_prior": None, "prior_penalty": None}
    if not count:
        return empty
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            whitened = design * scales
            observations = values
            data_decomposition = _factor_svd(whitened, rank_rtol)
            data_rank, data_condition = data_decomposition[3:]
            augmented = np.vstack((whitened, prior_root * scales)) if prior_used else whitened
            right = np.r_[observations, prior_root @ centre] if prior_used else observations
            left, singular, vectors, rank, condition = _factor_svd(augmented, rank_rtol) if prior_used else data_decomposition
            information_data = (whitened / scales).T @ (whitened / scales)
            information_prior = prior_root.T @ prior_root
            information = information_data + information_prior
            diagnostics = {"data_rank": data_rank, "data_identifiable": data_rank == parameters,
                "data_dof": count - data_rank, "data_condition_scaled": data_condition,
                "singular_values_scaled": singular.tolist(), "data_singular_values_scaled": data_decomposition[1].tolist(),
                "posterior_rank": rank, "fisher_data": information_data.tolist(), "fisher_prior": information_prior.tolist()}
            if rank < parameters:
                return {**empty, **diagnostics, "reason": "rank_deficient", "rank": rank, "dof": None if prior_used else count - rank,
                        "condition_scaled": condition, "fisher": information.tolist()}
            # Parameter estimate comes from whitened LS, not inverse(F) @ RHS.
            estimate_scaled, _, solver_rank, _ = np.linalg.lstsq(augmented, right, rcond=rank_rtol)
            if solver_rank != rank:
                raise np.linalg.LinAlgError("Inconsistent numerical rank")
            estimate = estimate_scaled * scales
            uncertainty_factor = (vectors.T / singular) * scales[:, None]
            parameter_covariance = uncertainty_factor @ uncertainty_factor.T
            noise_gain_scaled = (vectors.T / singular) @ left[:count].T
            noise_gain = noise_gain_scaled * scales[:, None]
            sampling_covariance = noise_gain @ noise_gain.T
            resolution_scaled = noise_gain_scaled @ whitened
            expected_estimate = centre + noise_gain @ (expectation - design @ centre) if expectation is not None else None
            residuals = values - design @ estimate
            chi_square = float(residuals @ residuals)
            penalty = prior_root @ (estimate - centre)
            prior_penalty = float(penalty @ penalty)
    except (np.linalg.LinAlgError, FloatingPointError, ValueError) as error:
        raise PlannerError("ESTIMATOR_NUMERIC_FAILURE", "Не удалось устойчиво решить объявленную Gaussian задачу") from error
    if not all(np.isfinite(value).all() for value in (estimate, parameter_covariance, sampling_covariance, resolution_scaled, information, residuals)) or not all(math.isfinite(value) for value in (chi_square, prior_penalty)):
        raise PlannerError("ESTIMATOR_NUMERIC_FAILURE", "Результат выходит за конечный численный диапазон")
    if expected_estimate is not None and not np.isfinite(expected_estimate).all():
        raise PlannerError('ESTIMATOR_NUMERIC_FAILURE', 'Ожидаемая оценка вне конечного диапазона')
    dof = None if prior_used else count - rank
    return {**empty, **diagnostics, "status": "VALID", "identifiable": True, "reason": None, "rank": rank, "dof": dof,
            "condition_scaled": condition, "estimate": estimate.tolist(), "covariance": parameter_covariance.tolist(),
            "fisher": information.tolist(), "residuals_whitened": residuals.tolist(), "chi_square": chi_square,
            "reduced_chi_square": chi_square / dof if dof else None, "prior_penalty": prior_penalty,
            "sampling_covariance": sampling_covariance.tolist(), "resolution_scaled": resolution_scaled.tolist(),
            "expected_estimate": expected_estimate.tolist() if expected_estimate is not None else None}


def linear_gaussian_estimate(design, measurements, covariance, *, parameter_scales, rank_rtol,
                             prior_covariance=None, prior_precision=None, prior_mean=None):
    """Whiten full known covariance and solve; residuals retain measurement units."""
    try:
        design, values = np.asarray(design, dtype=float), np.asarray(measurements, dtype=float)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('ESTIMATOR_INPUT_INVALID', 'Нужны численные design и measurements') from error
    if (design.ndim != 2 or not design.shape[1] or values.shape != (design.shape[0],)
            or not np.isfinite(design).all() or not np.isfinite(values).all()):
        raise PlannerError('ESTIMATOR_INPUT_INVALID', 'Неверные размеры design/measurements')
    if len(values):
        noise = covariance_matrix(covariance, size=len(values), positive_definite=True)
        try:
            factor = np.linalg.cholesky(noise)
            white_design = solve_triangular(factor, design, lower=True)
            white_values = solve_triangular(factor, values, lower=True)
        except (np.linalg.LinAlgError, ValueError) as error:
            raise PlannerError('ESTIMATOR_NUMERIC_FAILURE', 'Не удалось отбелить Gaussian задачу') from error
    else:
        if np.asarray(covariance).shape not in ((0,), (0, 0)):
            raise PlannerError('ESTIMATOR_INPUT_INVALID', 'Пустая выборка требует пустую covariance')
        white_design, white_values = design, values
    result = whitened_gaussian_estimate(white_design, white_values, parameter_scales=parameter_scales,
        rank_rtol=rank_rtol, prior_covariance=prior_covariance, prior_precision=prior_precision, prior_mean=prior_mean)
    result['residuals'] = None
    if result['estimate'] is not None:
        residual = values - design @ np.asarray(result['estimate'])
        if not np.isfinite(residual).all():
            raise PlannerError('ESTIMATOR_NUMERIC_FAILURE', 'Невязка вне конечного диапазона')
        result['residuals'] = residual.tolist()
    return result
