"""Только antennaarray L4 → L1: статистика ошибок ПВЗ сохранённого ансамбля.

Веса соответствуют вероятностям страт и числу реализаций. Результат условен
на идентифицируемые решения; их масса указана отдельно. std — дисперсия
конечного взвешенного эмпирического распределения, без поправки Бесселя.
Новые наблюдения и Monte Carlo здесь не генерируются.
"""

import math

import numpy as np
from scipy.stats import norm

from mission_planner.errors import PlannerError


def summarize_eop_errors(rows, confidence):
    """Получить bias/std/RMSE и coverage в физической системе параметров L4."""
    selected = [row for row in rows if row['science'] and row['science']['metrics'].get('identifiable')]
    mass = math.fsum(row['weight'] for row in selected)
    if not selected or mass <= 0:
        return {}
    weights = np.asarray([row['weight']/mass for row in selected], dtype=float)
    estimates = [row['science']['inference'] for row in selected]
    names = estimates[0]['parameter_names']
    if any(value['parameter_names'] != names for value in estimates):
        raise PlannerError('EOP_ENSEMBLE_BASIS_MISMATCH', 'Нельзя объединять ошибки разных систем параметров')
    errors = np.asarray([np.asarray(value['estimate']) - np.asarray(value['truth']) for value in estimates])
    formal_sigma = np.asarray([np.sqrt(np.diag(value['covariance'])) for value in estimates])
    if (errors.shape != (len(selected), len(names)) or formal_sigma.shape != errors.shape
            or not np.isfinite(errors).all() or not np.isfinite(formal_sigma).all()
            or not np.isfinite(weights).all() or np.any(weights < 0)):
        raise PlannerError('EOP_ENSEMBLE_INVALID', 'Нужны конечные согласованные ошибки, ковариации и неотрицательные веса')
    bias = weights @ errors
    # Центрирование до возведения в квадрат сохраняет малый разброс при bias.
    std = np.sqrt(weights @ (errors-bias)**2)
    covered = abs(errors) <= norm.ppf((1+confidence)/2) * formal_sigma
    distributions = {'schema': 'eop-error-ecdf-1.0', 'content_fields': ['parameters'], 'identifiable_probability_mass': mass,
                     'sample_count': int(np.count_nonzero(weights)), 'parameters': {}}
    for key, unit in (('xp_rad', 'rad'), ('yp_rad', 'rad'), ('ut1_s', 's')):
        if key not in names:
            continue  # Не угадывать физическую единицу чужой системы параметров.
        values = errors[:, names.index(key)]
        positive = weights > 0
        values, indices = np.unique(values[positive], return_inverse=True)
        probability = np.bincount(indices, weights=weights[positive])
        cumulative = np.cumsum(probability)
        cumulative[-1] = 1.  # Нормировка на mass уже выполнена; снять только roundoff суммы.
        distributions['parameters'][key] = {'unit': unit, 'errors': values.tolist(),
                                             'cumulative_probability': cumulative.tolist()}
    return {'names': names, 'bias': bias.tolist(), 'std': std.tolist(),
            'rmse': np.sqrt(weights @ errors**2).tolist(), 'coverage': (weights @ covered).tolist(),
            'nominal_interval_confidence': confidence,
            'conditioning': 'Условно на идентифицируемость и исполненные измерения',
            'identifiable_probability_mass': mass, 'sample_count': len(selected),
            'std_definition': 'weighted_empirical_population', 'error_distributions': distributions}
