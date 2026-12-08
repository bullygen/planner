"""Небесное поле: позиционный угол от севера к востоку, проекция в корпус.

Касательные единичные N/E получены дифференцированием сферического
направления по Dec/RA. Соглашение PA — Astropy coordinates/matchsep.html.
Это геометрия поля; модель привода или точности прибора здесь не задаётся.
"""

import math
from numbers import Real

import numpy as np
from scipy.spatial.transform import Rotation

from planner.errors import PlannerError


POSITION_ANGLE_FRAME = "ICRF_north_through_east"


def field_axis_body(center_icrf_rad, position_angle_rad, quaternion_wxyz):
    """Единичная ось поля в корпусе при Q: из системы корпуса в ICRF.

    На точном полюсе меридиан задаётся входным RA. Направление поля
    d = N cos(PA) + E sin(PA); возврат Q⁻¹ d не изменяет небесное поле.
    """
    try:
        ra, dec = center_icrf_rad
        if (any(not isinstance(v, Real) or isinstance(v, (bool, np.bool_)) or not math.isfinite(v)
                for v in (ra, dec, position_angle_rad))
                or not 0 <= ra < 2 * math.pi or not -math.pi / 2 <= dec <= math.pi / 2):
            raise ValueError("sky coordinates")
        q = np.asarray(quaternion_wxyz, dtype=float)
        if q.shape != (4,) or not np.isfinite(q).all() or not np.isclose(np.linalg.norm(q), 1., atol=1e-8, rtol=0):
            raise ValueError("quaternion")
        north = np.array([-math.cos(ra) * math.sin(dec), -math.sin(ra) * math.sin(dec), math.cos(dec)])
        east = np.array([-math.sin(ra), math.cos(ra), 0.])
        direction = north * math.cos(position_angle_rad) + east * math.sin(position_angle_rad)
        return Rotation.from_quat(q, scalar_first=True).inv().apply(direction).tolist()
    except (TypeError, ValueError) as error:
        raise PlannerError("FIELD_GEOMETRY_INVALID", "Нужны конечные RA/Dec/PA и единичная ориентация из системы корпуса в ICRF") from error
