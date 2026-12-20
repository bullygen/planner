"""L3 spacecraft/svlbi: граница момента в начальном состоянии маховиков.

Начальный H=I_z ω берётся из входа, а не из первого выходного шага SOAP.
Осевая симметрия и единицы описаны в docs/planner/L3_simulator/spacecraft/simulator.md. Антенны не используют модуль.
"""

import math

from planner.domain import Violation
from planner.errors import PlannerError
from planner.ports.schema import finite_number


def validated_wheel_limits(config):
    """Проверить предел каждого ротора до SOAP; вернуть пределы и их число.

    APS использует собственные пределы момента в N m s, отдельно от native
    speed_limit. Неверный тип/размер этой настройки не требует физического
    прогона. Подробную геометрию блоков проверяет сам контракт SOAP payload.
    """
    try:
        limits = config['wheel_momentum_limits_nms']
        count = config['soap_payload']['control_systems']['reaction_wheels']['count']
    except (KeyError, TypeError) as error:
        raise PlannerError('PHYSICAL_INPUT_INVALID',
            'Нужны число маховиков SOAP и предел момента каждого ротора') from error
    if (type(count) is not int or count <= 0 or not isinstance(limits, (list, tuple))
            or len(limits) != count
            or any(not finite_number(value) or value <= 0
                   for value in limits)):
        raise PlannerError('PHYSICAL_INPUT_INVALID',
            'Нужен положительный конечный предел момента каждого маховика в N m s')
    return limits, count


def initial_wheel_momenta(groups):
    """Начальные моменты роторов в Н·м·с по порядку групп, со знаком скорости."""
    return [group["inertia"][2] * speed for group in groups for speed in group["initial_speed"]]


def initial_wheel_violations(payload, limits, horizon_s):
    """Нельзя исправить уже нарушенный hard limit действием в будущем."""
    try:
        wheels = payload["control_systems"]["reaction_wheels"]
        if any(len(group["initial_speed"]) != 4 for group in wheels["parameters"]):
            raise ValueError("four rotor speeds required")
        values = initial_wheel_momenta(wheels["parameters"])
        if len(values) != wheels["count"] or len(values) != len(limits) or not all(math.isfinite(v) for v in values):
            raise ValueError("wheel count or finite state")
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("PHYSICAL_INPUT_INVALID", "Нужны начальная скорость и осевой момент инерции каждого маховика") from error
    return [Violation(name=f"initial-wheel-{i+1}", code="1631_WHEEL_INITIAL_LIMIT",
        message="Начальный момент маховика уже превышает hard limit; разгрузка в будущем не исправляет прошлое",
        observed=value, limit=limit, time_range=[0., horizon_s], causal_tags=["initial_state", "wheel_momentum"])
        for i, (value, limit) in enumerate(zip(values, limits)) if abs(value) > limit]
