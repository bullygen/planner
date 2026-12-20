"""L3 spacecraft/svlbi: входы однозвенной тепловой модели до запуска SOAP.

Пределы относятся к выбранному узлу, а не ко всей температурной карте КА.
Этот контракт не нужен антенному twin и не подтверждает калибровку модели.
"""

from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.telemetry.units import THERMAL
from planner.ports.schema import finite_number


def validate_thermal(snapshot):
    """Не давать NaN/нефизическим коэффициентам скрыть температурное нарушение."""
    resources = snapshot.config.get("resources", {})
    if not isinstance(resources, dict):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужна ресурсная конфигурация")
    thermal = resources.get("thermal")
    if thermal is None:
        if not snapshot.sandbox:
            raise PlannerError("PHYSICAL_INPUT_MISSING", "Production требует входов тепловой модели")
        return None
    temperatures = ("initial_temperature_k", "min_temperature_k", "max_temperature_k")
    fields = (*temperatures, "sink_temperature_k", "heat_capacity_j_k", "emissivity", "radiator_area_m2",
              "external_heat_w", "electrical_heat_fraction", "tolerance_k", "max_step_s")
    if not isinstance(thermal, dict):
        raise PlannerError("THERMAL_INPUT_INVALID", "thermal должен содержать параметры теплового узла")
    for field in fields:
        if not finite_number(thermal.get(field)):
            raise PlannerError("THERMAL_INPUT_INVALID", "Нужен конечный числовой параметр тепловой модели", field=field)
    # Модель требует T > 0, разрешает нулевую площадь радиатора и знаковый внешний поток.
    for field in (*temperatures, "heat_capacity_j_k", "tolerance_k", "max_step_s"):
        valid = thermal[field] > 0 if field in temperatures else THERMAL[field].accepts(thermal[field])
        if not valid:
            raise PlannerError("THERMAL_INPUT_INVALID", "Параметр должен быть положительным", field=field)
    for field in ("sink_temperature_k", "radiator_area_m2"):
        valid = thermal[field] >= 0 if field == "radiator_area_m2" else THERMAL[field].accepts(thermal[field])
        if not valid:
            raise PlannerError("THERMAL_INPUT_INVALID", "Параметр не может быть отрицательным", field=field)
    for field in ("emissivity", "electrical_heat_fraction"):
        if not THERMAL[field].accepts(thermal[field]):
            raise PlannerError("THERMAL_INPUT_INVALID", "Доля должна лежать от 0 до 1", field=field)
    if thermal["min_temperature_k"] > thermal["max_temperature_k"]:
        raise PlannerError("THERMAL_INPUT_INVALID", "Минимальная температура не превышает максимальную")
    event_tolerance = thermal.get("event_time_tolerance_s", 1e-6)
    if not finite_number(event_tolerance) or event_tolerance <= 0:
        raise PlannerError("THERMAL_INPUT_INVALID", "Нужен положительный event_time_tolerance_s")
    # Начальная температура вне рабочего диапазона — физическое нарушение,
    # а не ошибка формата. Сохраняем её для отчёта L3 о начальном состоянии.
    return thermal


def thermal_interval(initial, heat_w, configuration, duration_s):
    """Тот же T⁴ баланс, с локализацией входа/выхода за пределы одного узла.

    На интервале с постоянными Q и коэффициентами автономная одномерная ODE
    монотонна до равновесия. Поэтому достаточно разбить её по пересечениям
    двух пределов. Для нулевого излучения время аналитическое; иначе бисекция
    вызывает существующий RK4. Численная скобка не является инженерным допуском.
    """
    from planner.plugins.twin.spacecraft import _resource_core
    c = configuration
    def at(time_s):
        try:
            return _resource_core.thermal_step(initial, heat_w, c["heat_capacity_j_k"], c["emissivity"],
                c["radiator_area_m2"], c["sink_temperature_k"], time_s, c["tolerance_k"], c["max_step_s"])
        except (RuntimeError, ValueError, OverflowError) as error:
            raise PlannerError("THERMAL_INTEGRATION_FAILED", "Тепловая модель не дала допустимой температуры") from error
    final = at(duration_s)
    limits = (c["min_temperature_k"], c["max_temperature_k"])
    points = [(0., initial, (0., 0.)), (duration_s, final, (duration_s, duration_s))]
    events = []
    if final != initial:
        for limit in sorted(set(limits)):
            if not min(initial, final) <= limit <= max(initial, final):
                continue
            if limit == initial or limit == final:
                low = high = 0. if limit == initial else duration_s
                method = "interval_endpoint"
            elif c["emissivity"] == 0 or c["radiator_area_m2"] == 0:
                instant = (limit - initial) * c["heat_capacity_j_k"] / heat_w
                low = high = max(0., min(duration_s, instant))
                method = "constant_heat_analytic"
            else:
                low, high = 0., duration_s
                tolerance = c.get("event_time_tolerance_s", 1e-6)
                for _ in range(64):
                    if high - low <= tolerance:
                        break
                    middle = (low + high) / 2
                    if (at(middle) < limit) == (initial < final):
                        low = middle
                    else:
                        high = middle
                if high - low > tolerance:
                    raise PlannerError("THERMAL_EVENT_NOT_CONVERGED", "Пересечение предела не локализовано")
                method = "existing_rk4_bisection"
            instant = (low + high) / 2
            if 0 < instant < duration_s:
                points.append((instant, limit, (low, high)))
            events.append({"time_offset_s": instant, "time_bracket_s": [low, high], "limit_k": limit,
                           "direction": "heating" if final > initial else "cooling", "method": method})
    points.sort(key=lambda row: row[0])
    violations = []
    for left, right in zip(points, points[1:]):
        midpoint_temperature = (left[1] + right[1]) / 2
        if limits[0] <= midpoint_temperature <= limits[1]:
            continue
        observed = min(left[1], right[1]) if midpoint_temperature < limits[0] else max(left[1], right[1])
        # Расширить недопустимый участок на численную скобку события.
        violations.append({"start_offset_s": left[2][0], "end_offset_s": right[2][1],
                           "observed_k": observed, "limits_k": list(limits)})
    events.sort(key=lambda event: event["time_offset_s"])
    return {"temperature_k": final, "crossings": events, "violations": violations}
