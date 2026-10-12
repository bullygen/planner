"""L4 КРСДБ: fidelity изображения по Andrianov et al., arXiv:2006.10120, Eq. (1).

https://arxiv.org/html/2006.10120v2
Это сравнение пикселей в одной шкале Jy/pixel, не uv score и не корреляция.
"""

import math

import numpy as np

from mission_planner.errors import PlannerError


def image_fidelity(reference, reconstructed):
    """F=max(M)/RMS(I−M), без подгонки потока, сдвига или нормировки изображений.

    Общий масштаб только предотвращает overflow/underflow при вычислении нормы;
    он сокращается в отношении. При точном совпадении F=+∞: JSON хранит null
    с явным статусом, обратная метрика равна нулю и пригодна для min-цели L1.
    """
    model, image = np.asarray(reference, dtype=float), np.asarray(reconstructed, dtype=float)
    if (model.ndim != 2 or model.shape != image.shape or not model.size
            or not np.isfinite(model).all() or not np.isfinite(image).all()
            or np.any(model < 0) or model.max() <= 0):
        raise PlannerError('IMAGE_METRIC_INVALID', 'Нужны соразмерные конечные изображения и положительный пик эталона')
    if np.array_equal(model, image):
        return {'value': None, 'inverse': 0., 'status': 'exact_match_infinite', 'normalization': 'none'}
    scale = max(float(model.max()), float(np.max(np.abs(image))))
    difference = image / scale - model / scale
    rms = float(np.linalg.norm(difference.ravel())) / math.sqrt(model.size)
    peak = float(model.max()) / scale
    if not rms > 0 or not peak > 0:
        raise PlannerError('IMAGE_METRIC_RANGE', 'Недостаточная численная точность для отношения peak/RMS')
    value, inverse = peak / rms, rms / peak
    if not math.isfinite(value) or not math.isfinite(inverse) or value <= 0 or inverse <= 0:
        raise PlannerError('IMAGE_METRIC_RANGE', 'Fidelity выходит за конечный числовой диапазон')
    return {'value': value, 'inverse': inverse, 'status': 'finite', 'normalization': 'none'}
