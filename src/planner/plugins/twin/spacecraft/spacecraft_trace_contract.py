"""L3 spacecraft/SVLBI: полнота native вывода и попадание отказа в наблюдение.

Проверяется покрытие объявленной выходной сетки, а не непрерывная допустимость
между отсчётами. Это контракт телеметрии SOAP, не общий MSB тип.
"""

from itertools import pairwise
import math

from planner.domain import Violation
from planner.errors import PlannerError


def native_trace_coverage(rows, horizon_s, output_step_s):
    """Начало/конец и внутренние разрывы обеих таблиц, без разворачивания сетки.

    Native telemetry может начинаться с первого шага; ephemeris содержит t=0.
    Допуск 1 µs соответствует разрешению parse_timestamp, не физическому запасу.
    Ошибка полноты делает весь rollout неподтверждённым.
    """
    if not math.isfinite(output_step_s) or output_step_s <= 0 or not math.isfinite(horizon_s) or horizon_s < 0:
        raise PlannerError("SOAP_TRACE_INPUT_INVALID", "Нужны конечные горизонт ≥0 и шаг вывода >0")
    errors = []
    for table in ("ephemeris", "telemetry"):
        moments = [row["time_s"] for row in rows if row.get("table") == table]
        failure = None
        if not moments or not all(math.isfinite(t) for t in moments):
            failure = {"reason": "missing_or_nonfinite"}
        elif (moments[0] < -1e-6 or moments[-1] > horizon_s + 1e-6
                or moments[0] > (0. if table == "ephemeris" else output_step_s) + 1e-6
                or moments[-1] < horizon_s - 1e-6):
            failure = {"reason": "endpoints", "first_s": moments[0], "last_s": moments[-1]}
        else:
            for before, after in pairwise(moments):
                if after <= before or after - before > output_step_s + 1e-6:
                    failure = {"reason": "gap", "before_s": before, "after_s": after}
                    break
        if failure:
            errors.append(Violation(name=f"coverage-{table}", code="1230_SOAP_TRACE_INCOMPLETE",
                message="Вывод SOAP не покрывает объявленную сетку: результат не подтверждён",
                observed={"table": table, "maximum_gap_s": output_step_s, **failure}))
    return errors


def violation_affects_observation(violation, action):
    """Точечное нарушение на любой границе наблюдения нельзя потерять при mask.

    Интервальные балансы используют пересечение полуоткрытых интервалов.
    Критический отказ энергии/топлива сохраняет влияние на дальнейшие действия.
    """
    if violation.code in {'1624_VIRK_CONFIGURATION_INVALID', '0324_DOWNLINK_GEOMETRY_MISSING',
                          '0326_DOWNLINK_NOT_VISIBLE', '0737_MOUNT_BEAM_MISSED', '0738_MOUNT_CHANNEL_CONFLICT',
                          '0739_MOUNT_COVERAGE_MISSING', '0740_MOUNT_DIRECTION_RATE_LIMIT',
                          '0742_MOUNT_DYNAMICS_UNKNOWN', '0743_MOUNT_TIME_INVALID'}:
        # Неудавшийся радиоканал изменяет чтение SSD и последующий баланс.
        # Само его совпадение по времени с наблюдением не портит запись.
        return action.name in violation.activity_ids
    if not violation.time_range:
        return True
    begin, end = violation.time_range[0], violation.time_range[-1]
    if violation.code in {"0116_BATTERY_CRITICAL", "0950_PROPELLANT_RESERVE"} and begin <= action.get_end_s():
        return True
    if begin == end:
        return action.start_s <= begin <= action.get_end_s()
    return begin < action.get_end_s() and end > action.start_s
