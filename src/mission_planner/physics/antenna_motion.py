"""L2/L3 antennaarray: состояние оси внутри ограниченного по v/a движения.

Кинематика жёсткой оси, без jerk/упругости/модели servo. Каждый участок точно
интегрирует dq/dt=v, dv/dt=a=const. Вывод и первичные источники:
docs/scenarios/antenna/ANTENNA_MOTION.md. Никаких моделей ресурсов КА и SOAP здесь нет.
"""

import math
from dataclasses import dataclass

from mission_planner.errors import PlannerError

DRIVE_STATE_FIELDS = ('az_deg', 'el_deg', 'az_velocity_deg_s', 'el_velocity_deg_s')


def drive_state_vector(state):
    """Одинаковый контракт L2/GDS и L3: две координаты и две скорости."""
    return [state['az_deg'], state['el_deg'], state.get('az_velocity_deg_s', 0.), state.get('el_velocity_deg_s', 0.)]


@dataclass(frozen=True)
class AxisMotion:
    """Положение [deg], скорость [deg/s], фазы (длительность [s], a [deg/s²])."""

    position_deg: float
    velocity_deg_s: float
    phases: tuple[tuple[float, float], ...]

    @property
    def duration_s(self):
        return sum(duration for duration, _ in self.phases)

    def state(self, elapsed_s):
        """Точное интегрирование участка; возврат также пройденного угла, не Δq."""
        if not math.isfinite(elapsed_s) or not 0 <= elapsed_s <= self.duration_s:
            raise PlannerError("MOTION_TIME_RANGE", "Время вне траектории оси")
        position, velocity, path = self.position_deg, self.velocity_deg_s, 0.
        remaining, active_acceleration = elapsed_s, 0.
        for duration, acceleration in self.phases:
            dt = min(remaining, duration)
            displacement = velocity * dt + .5 * acceleration * dt**2
            # При развороте оси ∫|v|dt нельзя подменять модулем перемещения.
            zero = -velocity / acceleration if acceleration else -1.
            if 0 < zero < dt:
                before = velocity * zero + .5 * acceleration * zero**2
                path += abs(before) + abs(displacement - before)
            else:
                path += abs(displacement)
            position += displacement
            velocity += acceleration * dt
            remaining -= dt
            if dt < duration:
                active_acceleration = acceleration
                break
        if elapsed_s == self.duration_s:
            active_acceleration = 0.
        return {"position_deg": position, "velocity_deg_s": velocity,
                "acceleration_deg_s2": active_acceleration, "path_deg": path}

    def position_bounds(self):
        """Экстремумы q на границах фаз и в точках v=0, без дискретизации времени."""
        position, velocity = self.position_deg, self.velocity_deg_s
        positions = [position]
        for duration, acceleration in self.phases:
            zero = -velocity / acceleration if acceleration else -1.
            if 0 < zero < duration:
                positions.append(position + velocity * zero + .5 * acceleration * zero**2)
            position += velocity * duration + .5 * acceleration * duration**2
            velocity += acceleration * duration
            positions.append(position)
        return min(positions), max(positions)

    def record(self):
        """Публичные SI/degree данные, пригодные для JSON telemetry без Python объекта."""
        return {"position_deg": self.position_deg, "velocity_deg_s": self.velocity_deg_s,
                "phases": [[duration, acceleration] for duration, acceleration in self.phases],
                "duration_s": self.duration_s}


def _finite(*values):
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Параметры оси должны быть конечными числами")


def axis_motion(position_deg, velocity_deg_s, target_deg, target_velocity_deg_s,
                max_speed_deg_s, acceleration_deg_s2):
    """Кратчайшее движение с |v|≤V, |a|≤A между двумя состояниями (q,v).

Для каждого знака s рассматриваются +sA, sV, -sA. Треугольная вершина
p² = sA(q1-q0) + (v0²+v1²)/2; при p>V появляется участок постоянной скорости.
Два направления нужны для остановки с перелётом и возврата к близкой цели.
"""
    _finite(position_deg, velocity_deg_s, target_deg, target_velocity_deg_s,
            max_speed_deg_s, acceleration_deg_s2)
    speed, acceleration = max_speed_deg_s, acceleration_deg_s2
    if speed <= 0 or acceleration <= 0:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Нужны положительные скорость и ускорение")
    if max(abs(velocity_deg_s), abs(target_velocity_deg_s)) > speed:
        # Нельзя обрезать реальную начальную скорость новым ограничением.
        raise PlannerError("DRIVE_SPEED_EXCEEDED", "Начальная или конечная скорость выше предела; требуется явный переход торможения")
    if position_deg == target_deg and velocity_deg_s == target_velocity_deg_s:
        return AxisMotion(position_deg, velocity_deg_s, ())
    candidates = []
    for direction in (1., -1.):
        distance = direction * (target_deg - position_deg)
        first, last = direction * velocity_deg_s, direction * target_velocity_deg_s
        peak_squared = acceleration * distance + .5 * (first**2 + last**2)
        if peak_squared < 0:
            continue
        peak = min(speed, math.sqrt(peak_squared))
        up, down = (peak - first) / acceleration, (peak - last) / acceleration
        # Только допуск float roundoff, не физический margin и не эвристика.
        tolerance = 32 * math.ulp(max(1., abs(first), abs(last), peak)) / acceleration
        if up < -tolerance or down < -tolerance:
            continue
        up, down = max(0., up), max(0., down)
        cruise = 0.
        if peak_squared > speed**2:
            ramp_distance = (2 * speed**2 - first**2 - last**2) / (2 * acceleration)
            cruise = (distance - ramp_distance) / speed
            if cruise < -tolerance:
                continue
            cruise = max(0., cruise)
        phases = tuple((duration, value) for duration, value in (
            (up, direction * acceleration), (cruise, 0.), (down, -direction * acceleration)) if duration > 0)
        candidates.append(AxisMotion(position_deg, velocity_deg_s, phases))
    if not candidates:
        raise PlannerError("DRIVE_PROFILE_INFEASIBLE", "Нет траектории между заданными состояниями оси")
    return min(candidates, key=lambda candidate: candidate.duration_s)


def braking_motion(position_deg, velocity_deg_s, deceleration_deg_s2):
    """Управляемая остановка: t=|v|/A, Δq=v|v|/(2A); без мгновенного сброса v.

Применимость требует работоспособного привода и подтверждённого доступного
замедления. Отказ питания/потеря управления не моделируются этой функцией.
"""
    _finite(position_deg, velocity_deg_s, deceleration_deg_s2)
    if deceleration_deg_s2 <= 0:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Нужно положительное доступное замедление")
    phases = () if velocity_deg_s == 0 else ((abs(velocity_deg_s) / deceleration_deg_s2,
                                            -math.copysign(deceleration_deg_s2, velocity_deg_s)),)
    return AxisMotion(position_deg, velocity_deg_s, phases)


def axis_motion_at_duration(position_deg, velocity_deg_s, target_deg, target_velocity_deg_s,
                            max_speed_deg_s, acceleration_deg_s2, duration_s):
    """Синхронизированный профиль a0 / cruise / a1 с заданным общим временем.

Из интегрирования: D=p*T−(p−v0)²/(2*a0)+(p−v1)²/(2*a1).
Проверяются все четыре сочетания a0,a1=±A, а не только разгон/торможение:
монотонное изменение скорости может требовать одинакового знака ускорений.
"""
    _finite(duration_s)
    minimum = axis_motion(position_deg, velocity_deg_s, target_deg, target_velocity_deg_s,
                          max_speed_deg_s, acceleration_deg_s2)
    tolerance = 64 * math.ulp(max(1., duration_s, minimum.duration_s))
    if duration_s < 0 or duration_s < minimum.duration_s - tolerance:
        raise PlannerError("DRIVE_DURATION_INFEASIBLE", "Общее время меньше минимального времени оси")
    if duration_s == 0:
        return minimum
    acceleration, speed = acceleration_deg_s2, max_speed_deg_s
    candidates = []
    for first_sign in (1., -1.):
        for last_sign in (1., -1.):
            a = last_sign - first_sign
            b = 2 * (acceleration * duration_s + first_sign * velocity_deg_s - last_sign * target_velocity_deg_s)
            c = (-first_sign * velocity_deg_s**2 + last_sign * target_velocity_deg_s**2
                 - 2 * acceleration * (target_deg - position_deg))
            if a == 0:
                peaks = (-c / b,) if b else (velocity_deg_s, target_velocity_deg_s) if c == 0 else ()
            else:
                discriminant = b**2 - 4 * a * c
                if discriminant < -64 * math.ulp(max(1., b**2, abs(4 * a * c))):
                    continue
                root = math.sqrt(max(0., discriminant))
                large = -.5 * (b + math.copysign(root, b))
                peaks = (large / a, c / large) if large else (0.,)
            for peak in peaks:
                up = (peak - velocity_deg_s) / (first_sign * acceleration)
                down = (target_velocity_deg_s - peak) / (last_sign * acceleration)
                cruise = duration_s - up - down
                if min(up, down, cruise) < -tolerance or abs(peak) > speed + acceleration * tolerance:
                    continue
                phases = tuple((max(0., dt), value) for dt, value in (
                    (up, first_sign * acceleration), (cruise, 0.), (down, last_sign * acceleration)) if dt > 0)
                candidates.append(AxisMotion(position_deg, velocity_deg_s, phases))
    if not candidates:
        raise PlannerError("DRIVE_DURATION_INFEASIBLE", "Нет профиля оси с заданным общим временем")
    return min(candidates, key=lambda motion: motion.state(motion.duration_s)['path_deg'])


def require_axis_limits(motion, limits_deg):
    """Проверить всю траекторию, включая перелёт при ненулевой скорости."""
    if len(limits_deg) != 2:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Нужны нижний и верхний пределы оси")
    _finite(*limits_deg)
    if limits_deg[0] >= limits_deg[1]:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Пределы оси должны возрастать")
    lower, upper = motion.position_bounds()
    tolerance = 16 * math.ulp(max(1., abs(lower), abs(upper), *(abs(x) for x in limits_deg)))
    if lower < limits_deg[0] - tolerance or upper > limits_deg[1] + tolerance:
        raise PlannerError("DRIVE_PATH_LIMIT", "Путь оси выходит за механические пределы",
                           position_bounds_deg=[lower, upper], limits_deg=list(limits_deg))
    return motion
