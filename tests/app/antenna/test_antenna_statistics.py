"""Сохранённые векторы ошибок и три учебные задержки; без GDS/MC/реальных ПВЗ."""

import numpy as np


def error_row(weight, error, *, identifiable=True):
    """Заданные ошибки в физических единицах, не результат симуляции сети."""
    scales = np.array([1e-9, 1e-9, 1e-5])
    return {'weight': weight, 'science': {'metrics': {'identifiable': identifiable},
        'inference': {'parameter_names': ['xp_rad', 'yp_rad', 'ut1_s'],
                      'truth': [0., 0., 0.], 'estimate': (np.asarray(error)*scales).tolist(),
                      'covariance': np.diag(scales**2).tolist()}}}

__test__ = False
