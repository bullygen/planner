"""Antennaarray L2/L3: двухосевая кинематика с непрерывными q/v и слежение.

Пределы скорости/ускорения и settle задаются инженером. Модель идеального
слежения не описывает упругость и servo error; см. docs/L3_simulator/antenna/simulator.md.
"""

import math
import sys

import numpy as np

from mission_planner.errors import PlannerError
from mission_planner.ports.runtime_budget import check_budget, memory_budget_bytes

from mission_planner.physics.astrometry.geometry import az_el
from mission_planner.physics.antenna.antenna_motion import axis_motion
from mission_planner.physics.antenna.antenna_motion import axis_motion_at_duration
from mission_planner.physics.antenna.antenna_motion import require_axis_limits
from mission_planner.physics.antenna.antenna_counters import long_slew_count
from mission_planner.physics.antenna.antenna_horizon import cap_margin
from mission_planner.physics.antenna.antenna_horizon import horizon_mask


def initial_drive_state(station: dict) -> dict:
    """Начало горизонта: сохранить заданный накопленный путь и не менять вход.

    Счётчик относится к перенаведениям до эпохи и нужен условиям износа/abort.
    Он не является путём, пройденным внутри нового плана.
    """
    state = dict(station["initial_state"], ready_s=0.)
    path = state.setdefault("cumulative_slew_deg", 0.)
    if type(path) not in (int, float) or not math.isfinite(path) or path < 0:
        raise PlannerError("DRIVE_INITIAL_STATE_INVALID", "Начальный cumulative_slew_deg должен быть конечным и неотрицательным")
    state["long_slew_count"] = long_slew_count(station, state, initial=True)
    return state


def axis_duration(distance_deg: float, speed_deg_s: float, acceleration_deg_s2: float) -> float:
    """Минимальное rest-to-rest время интегрированием ограничений скорости/ускорения."""
    if not all(math.isfinite(v) for v in (distance_deg, speed_deg_s, acceleration_deg_s2)) or speed_deg_s <= 0 or acceleration_deg_s2 <= 0:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "Нужны положительные скорость и ускорение")
    distance = abs(distance_deg)
    critical_distance = speed_deg_s**2 / acceleration_deg_s2
    if distance <= critical_distance:
        return 2 * math.sqrt(distance / acceleration_deg_s2)
    return distance / speed_deg_s + speed_deg_s / acceleration_deg_s2


def wrap_target(current_deg: float, target_deg: float, limits: list[float]) -> float:
    """Кратчайший путь только среди механически разрешённых ветвей азимута."""
    lower, upper = limits
    if not lower <= current_deg <= upper:
        raise PlannerError("AZIMUTH_WRAP", "Начальный азимут вне механических пределов")
    first, last = math.ceil((lower - target_deg) / 360), math.floor((upper - target_deg) / 360)
    options = [target_deg + 360 * k for k in range(first, last + 1)]
    if not options:
        raise PlannerError("AZIMUTH_WRAP", "Допустимая ветвь вращения отсутствует")
    return min(options, key=lambda value: abs(value - current_deg))


def tracking_state(station: dict, source: dict, epoch: str, time_s: float, eop: tuple,
                   *, reference_az_deg=None) -> dict:
    """Положение и производные идеального слежения по той же IAU геометрии.

Центральные пятиузловые формулы O(h⁴), сравнение h и h/2. Оценка Richardson
описывает численную производную, не точность астрометрии или servo. Формулы
выводятся дифференцированием интерполяционного многочлена (NIST DLMF §3.4).
"""
    options = station.get("tracking_numerics", {})
    if not isinstance(options, dict) or set(options) - {"step_s", "velocity_atol_deg_s", "acceleration_atol_deg_s2", "rtol", "path_step_s"}:
        raise PlannerError("TRACKING_NUMERICS_INVALID", "Неизвестные поля tracking_numerics; проверьте конфигурацию по справке")
    step = options.get("step_s", 1.)
    velocity_atol = options.get("velocity_atol_deg_s", 1e-7)
    acceleration_atol = options.get("acceleration_atol_deg_s2", 1e-7)
    rtol = options.get("rtol", 1e-5)
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0
           for x in (step, velocity_atol, acceleration_atol, rtol, options.get("path_step_s", 5.))):
        raise PlannerError("TRACKING_NUMERICS_INVALID", "Шаг и допуски численных производных должны быть положительными")
    positions = [az_el(source, station, epoch, time_s + i * step / 2, eop) for i in range(-4, 5)]
    az, el = positions[4]
    if not all(math.isfinite(value) for point in positions for value in point) or abs(el) >= 90.:
        raise PlannerError("TRACKING_SINGULARITY", "Азимут не определён в зените/надире или геометрия неконечна")
    # Разворачиваем локальную ветвь вокруг центрального положения, а не вокруг 0°.
    values = [[az + math.remainder(a - az, 360.), e] for a, e in positions]
    def derivatives(indices, h):
        rows = [values[i] for i in indices]
        velocity = [(rows[0][j] - 8 * rows[1][j] + 8 * rows[3][j] - rows[4][j]) / (12 * h) for j in (0, 1)]
        acceleration = [(-rows[0][j] + 16 * rows[1][j] - 30 * rows[2][j] + 16 * rows[3][j] - rows[4][j]) / (12 * h**2) for j in (0, 1)]
        return velocity, acceleration
    coarse = derivatives((0, 2, 4, 6, 8), step)
    fine = derivatives((2, 3, 4, 5, 6), step / 2)
    errors = [[abs(a - b) / 15 for a, b in zip(first, second)] for first, second in zip(coarse, fine)]
    if any(error > atol + rtol * abs(value) for order, atol in enumerate((velocity_atol, acceleration_atol))
           for error, value in zip(errors[order], fine[order])):
        raise PlannerError("TRACKING_DERIVATIVE_UNCONFIRMED", "Производные слежения не сошлись; уточните tracking_numerics", error_estimate=errors)
    result = {"az_deg": az if reference_az_deg is None else wrap_target(reference_az_deg, az, station["az_limits_deg"]),
              "el_deg": el, "time_s": time_s, "phase": "tracking",
              "derivative_error_estimate": {"velocity_deg_s": errors[0], "acceleration_deg_s2": errors[1]}}
    for index, axis in enumerate(("az", "el")):
        velocity, acceleration = fine[0][index], fine[1][index]
        if (abs(velocity) + errors[0][index] > station["max_" + axis + "_speed_deg_s"]
                or abs(acceleration) + errors[1][index] > station[axis + "_acceleration_deg_s2"]):
            raise PlannerError("TRACKING_DRIVE_LIMIT", "Скорость/ускорение слежения превышают предел привода", axis=axis)
        if not station[axis + "_limits_deg"][0] <= result[axis + "_deg"] <= station[axis + "_limits_deg"][1]:
            raise PlannerError("DRIVE_PATH_LIMIT", "Слежение вышло за механические пределы", axis=axis)
        result[axis + "_velocity_deg_s"] = velocity
        result[axis + "_acceleration_deg_s2"] = acceleration
    return result


def track_until(station: dict, source: dict, epoch: str, begin_s: float, end_s: float, eop: tuple,
                *, reference_az_deg: float) -> dict:
    """Провести ветвь азимута через tracking gap; память O(1) по длительности.

Проверка q/v/a производится на указанной сетке, не объявляется непрерывным
servo сертификатом. Сетку нельзя пропустить ради только последней точки:
после пересечения cable wrap возвращение в диапазон не устраняет нарушение.
"""
    step = station.get("tracking_numerics", {}).get("path_step_s", 5.)
    if not all(type(value) in (int, float) and math.isfinite(value) for value in (begin_s, end_s, step)) or end_s < begin_s or step <= 0:
        raise PlannerError("TRACKING_NUMERICS_INVALID", "Нужны возрастающий интервал слежения и положительный path_step_s")
    count = max(1, math.ceil((end_s - begin_s) / step))
    az = reference_az_deg
    for index in range(count + 1):
        sample = tracking_state(station, source, epoch, begin_s + (end_s - begin_s) * index / count, eop,
                                reference_az_deg=az)
        # Продолжается предыдущая ветвь, без выбора альтернативной механически
        # допустимой ветви при достижении cable wrap.
        continuous = az + math.remainder(sample["az_deg"] - az, 360.)
        if not station["az_limits_deg"][0] <= continuous <= station["az_limits_deg"][1]:
            raise PlannerError("DRIVE_PATH_LIMIT", "Непрерывная ветвь слежения вышла за пределы азимута")
        sample["az_deg"] = az = continuous
    return sample


def advance_drive_state(station: dict, state: dict, sources: dict, epoch: str, time_s: float, eop: tuple) -> dict:
    """Продолжить ранее назначенное слежение либо покой до заданного времени."""
    previous = state.get("ready_s", 0.)
    if time_s < previous:
        raise PlannerError("DRIVE_TIME_ORDER", "Нельзя продолжить привод назад во времени")
    source_id = state.get("tracking_source_id")
    if source_id is not None:
        sample = track_until(station, sources[source_id], epoch, previous, time_s, eop,
                             reference_az_deg=state["az_deg"])
        return dict(state, **{key: sample[key] for key in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s")}, ready_s=time_s)
    if time_s > previous and any(state.get(axis + "_velocity_deg_s", 0.) != 0. for axis in ("az", "el")):
        raise PlannerError("DRIVE_IDLE_COMMAND_REQUIRED", "Для движущегося начального состояния нужен заданный переход, а не неявный простой")
    return dict(state, ready_s=time_s)


def transition(station: dict, state: dict, source: dict, epoch: str, start_s: float, eop: tuple) -> dict:
    """Встреча с движущимся источником по положению И скорости обеих осей.

Оси синхронизируются к общему времени acquisition; settle проходит уже
в слежении. Скорость на границе не обнуляется и не обрезается до лимита.
"""
    duration = 0.0
    settle = station["settle_s"]
    if type(settle) not in (int, float) or not math.isfinite(settle) or settle < 0:
        raise PlannerError("DRIVE_PARAMETERS_INVALID", "settle_s должно быть конечным неотрицательным временем")
    # Геометрия меняется за время движения: решаем t = max T(q(t), v(t)).
    for _ in range(30):
        target = tracking_state(station, source, epoch, start_s + duration, eop, reference_az_deg=state["az_deg"])
        arguments = {axis: (state[axis + "_deg"], state.get(axis + "_velocity_deg_s", 0.),
                    target[axis + "_deg"], target[axis + "_velocity_deg_s"],
                    station["max_" + axis + "_speed_deg_s"], station[axis + "_acceleration_deg_s2"])
                    for axis in ("az", "el")}
        updated = max(axis_motion(*values).duration_s for values in arguments.values())
        if abs(updated - duration) < 1e-8 and duration >= updated:
            # Используем то же t, для которого вычислены q(t), v(t), без скачка
            # из-за последнего шага итерации. Отставание — только solver tolerance.
            motions = {axis: require_axis_limits(axis_motion_at_duration(*values, duration), station[axis + "_limits_deg"])
                       for axis, values in arguments.items()}
            end = track_until(station, source, epoch, start_s + duration, start_s + duration + settle, eop,
                              reference_az_deg=target["az_deg"])
            return {"duration_s": duration + settle, "acquisition_s": duration,
                    **{key: end[key] for key in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s")},
                    "angular_path_deg": sum(motion.state(motion.duration_s)["path_deg"] for motion in motions.values()),
                    "axis_motion": {axis: motion.record() for axis, motion in motions.items()},
                    "tracking": {"station": station, "source": source, "epoch": epoch, "start_s": start_s,
                                 "eop": list(eop), "reference_az_deg": target["az_deg"]},
                    "settle_s": settle}
        # Следующий floating-point отсчёт сверху обеспечивает T≥T_min после
        # сходимости. Это численный допуск, не запас физической длительности.
        # Монотонная итерация может сходиться снизу и не пересечь корень за
        # конечное число шагов. После достижения точности пробуем верхнюю
        # сторону того же численного допуска, затем заново проверяем T≥T_min.
        # Шаг должен лежать внутри допуска, иначе убывающая функция T(t)
        # образует цикл по обе стороны порога. Условие duration >= updated
        # выше всё равно проверяется заново для новой геометрии.
        duration = math.nextafter(updated + (5e-9 if abs(updated - duration) < 1e-8 else 0.), math.inf)
    raise PlannerError("TRANSITION_NOT_CONVERGED", "Не удалось подтвердить длительность перенаведения")


def transition_state(movement: dict, elapsed_s: float) -> dict:
    """Положение/скорость внутри slew и последующего settle в идеальном слежении."""
    from mission_planner.physics.antenna.antenna_motion import AxisMotion
    if not math.isfinite(elapsed_s) or not 0 <= elapsed_s <= movement["duration_s"]:
        raise PlannerError("MOTION_TIME_RANGE", "Время вне перенаведения/стабилизации")
    result = {"cumulative_slew_deg": 0.}
    for axis in ("az", "el"):
        record = movement["axis_motion"][axis]
        motion = AxisMotion(record["position_deg"], record["velocity_deg_s"], tuple(map(tuple, record["phases"])))
        sample = motion.state(min(elapsed_s, motion.duration_s))
        result.update({axis + "_deg": sample["position_deg"], axis + "_velocity_deg_s": sample["velocity_deg_s"],
                       axis + "_acceleration_deg_s2": sample["acceleration_deg_s2"]})
        result["cumulative_slew_deg"] += sample["path_deg"]
    result["phase"] = "slew" if elapsed_s < movement["acquisition_s"] else "settle" if elapsed_s < movement["duration_s"] else "ready"
    if elapsed_s >= movement["acquisition_s"]:
        context = movement["tracking"]
        sample = tracking_state(context["station"], context["source"], context["epoch"],
                                context["start_s"] + elapsed_s, tuple(context["eop"]),
                                reference_az_deg=context["reference_az_deg"])
        result.update({key: sample[key] for key in sample if key not in ("phase", "time_s")})
    return result


def available(station: dict, begin: float, end: float) -> bool:
    """Вся последовательность slew/settle/scan должна лежать вне outages."""
    return station.get("available", True) and not any(begin < b and a < end for a, b in station.get("unavailable", []))


def observing_available(record: dict, begin: float, end: float) -> bool:
    """Доступность наблюдений источника/станции на [begin,end), отдельно от привода.

station_outage запрещает данные, но не управление движением. Поэтому эти
интервалы проверяются только для scan, а не для slew/settle.
"""
    intervals = record.get("observation_unavailable", [])
    if (not isinstance(intervals, list) or any(not isinstance(pair, (list, tuple)) or len(pair) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in pair)
            or pair[0] >= pair[1] for pair in intervals)):
        raise PlannerError("OBSERVATION_AVAILABILITY_INVALID", "Нужны интервалы [начало, конец) в SI-секундах от эпохи")
    return record.get("enabled", True) and not any(begin < b and a < end for a, b in intervals)


def visibility(source: dict, station: dict, epoch: str, start: float, end: float, eop: tuple,
               *, step_s=5., retain_samples=True) -> dict:
    """Локальная маска с запасом сферической шапки между отсчётами.

    Граница условна на angular_speed_bound_rad_s, а не на одну лишь ERA rate.
    Прежние 7.4e-5 rad/s сохранены как явно объявленный operating envelope
    для фиксированных ICRF источников; это НЕ универсальная константа IERS.
    Подробности/источники: docs/L3_simulator/antenna/simulator.md. Внутренние потребители
    отключают сохранение samples, чтобы проверять сканы с постоянной памятью.
    """
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end, step_s))
            or end < start or step_s <= 0 or not math.isfinite((end - start) / step_s)):
        raise PlannerError("TIME_INVALID", "Неверный интервал видимости")
    options = station.get("visibility_numerics", {})
    if (not isinstance(options, dict) or set(options) - {"angular_speed_bound_rad_s", "memory_budget_bytes"}
            or type(retain_samples) is not bool):
        raise PlannerError("VISIBILITY_NUMERICS_INVALID", "Неизвестные настройки видимости или retain_samples не bool")
    speed = options.get("angular_speed_bound_rad_s", 7.4e-5)
    job_limit = memory_budget_bytes()
    memory_limit = options.get("memory_budget_bytes", job_limit or 64 * 1024**2)
    if (type(speed) not in (int, float) or not math.isfinite(speed) or speed <= 0
            or type(memory_limit) is not int or memory_limit <= 0):
        raise PlannerError("VISIBILITY_NUMERICS_INVALID", "Нужны положительный предел скорости и целочисленный бюджет памяти")
    if job_limit is not None:
        memory_limit = min(memory_limit, job_limit)
    minimum, knots, heights = horizon_mask(station)
    count = max(1, math.ceil((end - start) / step_s)) if end > start else 0
    # Python lists/float, запас для роста списков и сериализуемой копии.
    # Это оценка payload, не измеренный RSS и не замена внешней cgroup.
    estimated_bytes = 2 * (sys.getsizeof([]) * 2 + (count + 1) * (
        sys.getsizeof([0., 0.]) + 3 * sys.getsizeof(0.) + 2 * (sys.getsizeof([None]) - sys.getsizeof([]))))
    if retain_samples and estimated_bytes > memory_limit:
        raise PlannerError("VISIBILITY_MEMORY_BUDGET", "Диагностические отсчёты превышают бюджет; отключите retain_samples или увеличьте бюджет",
                           sample_count=count + 1, estimated_bytes=estimated_bytes, memory_budget_bytes=memory_limit)
    points, positions, margin = [], [], math.inf
    for index in range(count + 1):
        check_budget()
        time_s = start + (end - start) * (index / count) if count else start
        if index == count:
            time_s = end
        az, el = az_el(source, station, epoch, time_s, eop)
        if not (math.isfinite(az) and math.isfinite(el) and -90 <= el <= 90):
            raise PlannerError("VISIBILITY_GEOMETRY_INVALID", "Геометрия должна давать конечные az/el и высоту в [-90, 90]°")
        # Ячейка ближайшего sample: половина наибольшего соседнего шага.
        # Реальные float times учитываются, чтобы округление не уменьшало запас.
        before = start + (end - start) * ((index - 1) / count) if index else time_s
        after = (end if index + 1 == count else start + (end - start) * ((index + 1) / count)) if index < count else time_s
        radius = min(180., math.degrees(speed * (max(time_s - before, after - time_s) / 2)))
        margin = min(margin, cap_margin(az, el, radius, minimum, knots, heights))
        if retain_samples:
            points.append(time_s)
            positions.append([float(az), float(el)])
    return {"visible": margin >= 0, "elevation_margin_deg": margin,
            "az_el_deg": positions, "times_s": points, "sample_count": count + 1,
            "samples_retained": retain_samples, "angular_speed_bound_rad_s": speed,
            "verification": "spherical_cap_conditional_on_angular_speed_bound"}
