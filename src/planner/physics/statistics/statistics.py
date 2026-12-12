"""Проверяемые covariance, Gaussian sampling и интервалы биномиальной вероятности."""

import math
from numbers import Real

import numpy as np
from scipy.stats import beta, t

from planner.errors import PlannerError


def family_interval(values, confidence):
    """Student CI среднего по независимым семейным средним; один family не даёт CI.

    Независимость и применимость Student approximation задаёт эксперимент.
    Само различие ID семейств не доказывает эти предпосылки.
    """
    if not isinstance(confidence, Real) or isinstance(confidence, bool) or not 0 < confidence < 1:
        raise PlannerError("STATISTICS_INPUT_INVALID", "Нужен confidence между 0 и 1")
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise PlannerError("STATISTICS_INPUT_INVALID", "Нужен вектор средних независимых единиц")
    if not len(array) or not np.isfinite(array).all():
        return {"families": len(array), "mean": None, "interval": None}
    scale = float(np.max(np.abs(array))) or 1.
    scaled = array / scale
    mean = float(scaled.mean()) * scale
    if len(array) < 2:
        return {"families": len(array), "mean": mean, "interval": None}
    delta = float(t.ppf((1 + confidence) / 2, len(array) - 1) * scaled.std(ddof=1) / math.sqrt(len(array))) * scale
    interval = [mean - delta, mean + delta]
    result = {"families": len(array), "mean": mean, "interval": interval if all(map(math.isfinite, interval)) else None,
              "confidence": float(confidence), "method": "t_interval_independent_family_means"}
    if result["interval"] is None:
        result["interval_unavailable_reason"] = "numeric_range_exceeded"
    return result


def covariance_matrix(value, *, size=None, positive_definite=False):
    """Проверить PSD в безразмерной корреляционной форме, независимо от единиц.

Допуск на собственные значения относится к roundoff correlation matrix;
физические дисперсии и внедиагональные элементы здесь не исправляются.
"""
    try:
        matrix = np.asarray(value, dtype=float)
    except (ValueError, TypeError) as error:
        raise PlannerError("COVARIANCE_INVALID", "Covariance должна быть числовой матрицей") from error
    if matrix.ndim != 2 or matrix.shape[0] == 0 or matrix.shape[0] != matrix.shape[1] or (size is not None and matrix.shape != (size, size)):
        raise PlannerError("COVARIANCE_INVALID", "Размерность covariance не соответствует параметрам")
    if not np.isfinite(matrix).all() or not np.allclose(matrix, matrix.T, rtol=1e-10, atol=0.):
        raise PlannerError("COVARIANCE_INVALID", "Covariance должна быть конечной и симметричной")
    correlation, _ = _correlation(matrix)
    eig = np.linalg.eigvalsh(correlation)
    scale = max(float(np.max(np.abs(eig))), np.finfo(float).tiny)
    if eig.min() < -1e-12 * scale or (positive_definite and eig.min() <= 1e-14 * scale):
        raise PlannerError("COVARIANCE_INVALID", "Covariance не положительно определена/полуопределена")
    return matrix


def _correlation(matrix):
    """C = diag(sigma) R diag(sigma); нулевая дисперсия требует нулевой строки."""
    diagonal = np.diag(matrix)
    if np.any(diagonal < 0):
        raise PlannerError("COVARIANCE_INVALID", "Дисперсия не может быть отрицательной")
    sigma = np.sqrt(diagonal)
    active = sigma > 0
    if np.any(matrix[~active] != 0):
        raise PlannerError("COVARIANCE_INVALID", "Нулевая дисперсия несовместима с ненулевой covariance")
    denominator = np.where(active, sigma, 1.)
    correlation = matrix.copy()
    with np.errstate(over="ignore", invalid="ignore"):
        correlation /= denominator[:, None]
        correlation /= denominator[None, :]
    if not np.isfinite(correlation).all():
        raise PlannerError("COVARIANCE_INVALID", "Корреляционная матрица выходит за числовой диапазон")
    return correlation, sigma


def gaussian_factor(covariance):
    """Фактор L с L L^T = C, включая PSD; вычисляется один раз для ансамбля."""
    matrix = covariance_matrix(covariance)
    correlation, sigma = _correlation(matrix)
    eig, vectors = np.linalg.eigh(correlation)
    # Только отрицательный roundoff, уже ограниченный covariance_matrix.
    vectors *= np.sqrt(np.maximum(eig, 0))
    vectors *= sigma[:, None]
    return vectors


def gaussian_sample(covariance, rng, n=1):
    """PSD выборка с детерминированными компонентами и полной совместной covariance."""
    factor = gaussian_factor(covariance)
    return rng.standard_normal((n, len(factor))) @ factor.T


def binomial_interval(successes: int, total: int, confidence=.95):
    """Точный двусторонний Clopper–Pearson; ноль отказов не означает P=1 точно."""
    if total < 1 or not 0 <= successes <= total or not 0 < confidence < 1:
        raise PlannerError("STATISTICS_INVALID", "Некорректная биномиальная выборка")
    alpha = 1 - confidence
    return [0. if successes == 0 else float(beta.ppf(alpha / 2, successes, total - successes + 1)),
            1. if successes == total else float(beta.ppf(1 - alpha / 2, successes + 1, total - successes))]


def weighted_quantiles(values, weights, probabilities):
    """Обратная взвешенная эмпирическая CDF; без интерполяции неизвестных margin."""
    order = np.argsort(values)
    values, weights = np.asarray(values)[order], np.asarray(weights)[order]
    active = weights > 0
    values, weights = values[active], weights[active]
    cumulative = np.cumsum(weights) / weights.sum()
    return {str(q): float(values[min(np.searchsorted(cumulative, q), len(values) - 1)]) for q in probabilities}


def weighted_cvar(losses, weights, alpha=.95):
    """CVaR верхних (1−alpha) потерь с дробной массой на quantile, Rockafellar–Uryasev."""
    losses, weights = np.asarray(losses, dtype=float), np.asarray(weights, dtype=float)
    if not 0 <= alpha < 1 or len(losses) == 0 or losses.shape != weights.shape or np.any(weights < 0) or not np.isfinite([losses, weights]).all() or weights.sum() <= 0:
        raise PlannerError("STATISTICS_INVALID", "Некорректная взвешенная выборка CVaR")
    weights = weights / weights.sum()
    remaining, value = 1 - alpha, 0.
    for index in np.argsort(losses)[::-1]:
        mass = min(remaining, weights[index])
        value += mass * losses[index]
        remaining -= mass
        if remaining <= 1e-15:
            break
    return float(value / (1 - alpha))
