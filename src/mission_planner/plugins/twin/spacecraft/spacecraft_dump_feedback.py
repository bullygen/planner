"""L3 spacecraft/svlbi: native Δv разгрузки → время стабилизации и L2 feedback.

Не импортируется twin антенной сети. Измерение не заменяет динамику клапанов,
вибраций или тепловых процессов; применяется явное проектное правило времени.
"""

import math

import numpy as np

from mission_planner.domain import Violation
from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import propulsion_actions
from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import stabilization_after_dump
from mission_planner.plugins.twin.spacecraft.spacecraft_dump_failures import effective_policy


def dump_feedback(schedule, telemetry):
    """Проверить точные границы native команды, роторы, Δv и конечную скорость.

    Граница 0 имеет нулевые накопленные импульсы по определению запуска.
    Иные границы требуют настоящего отсчёта: их нельзя экстраполировать из
    соседнего вывода. Полный причинный replay пересчитывает требования заново.
    """
    actions = propulsion_actions(schedule)
    dumps = [a for a in actions if a.kind == "momentum_dump" and 'stabilization_goal_id' in a.parameters]
    by_goal = {a.goal_id: a for a in actions}
    rows = [r for r in telemetry if r.get("table") == "telemetry"]
    errors, durations, measurements = [], {}, []
    horizon = schedule.scenario.horizon_s

    def fail(code, message, action, observed=None, limit=None):
        # Невосстановленное управление запрещает и последующую науку.
        errors.append(Violation(name=f"dump-feedback-{len(errors)}", code=code, message=message,
            activity_ids=[action.name], time_range=[action.start_s, horizon], observed=observed, limit=limit,
            causal_tags=["native_dump", "stabilization"]))

    def at(t):
        matches = [r for r in rows if math.isclose(r["time_s"], t, abs_tol=1e-6, rel_tol=0)]
        return matches[0] if len(matches) == 1 else None

    def cumulative(row):
        value = np.array([row["delta_v_" + a + "_m_s"] for a in "xyz"] +
                         [row["delta_v_total_m_s"], row["propellant_used_kg"]], dtype=float)
        if not np.isfinite(value).all():
            raise ValueError("nonfinite cumulative propulsion")
        return value

    for action in dumps:
        p = action.parameters
        stabilization = by_goal.get(p["stabilization_goal_id"])
        receipt = {"dump_goal_id": action.goal_id, "stabilization_goal_id": p["stabilization_goal_id"],
                   "start_s": action.start_s, "end_s": action.get_end_s(),
                   "policy": effective_policy(schedule, action), "command_policy": p["stabilization_policy"],
                   "delta_v_measure": p["delta_v_measure"], "complete": False}
        measurements.append(receipt)
        begin, end = at(action.start_s), at(action.get_end_s())
        try:
            origin = np.zeros(5) if action.start_s == 0 else cumulative(begin)
            change = cumulative(end) - origin
            if min(change[3:]) < -1e-12 or change[3] + 1e-10 < np.linalg.norm(change[:3]):
                raise ValueError("inconsistent cumulative propulsion")
            change[3:] = np.maximum(change[3:], 0.)
            wheel = np.array([end[f"rw_{i+1}"] for i in range(len(p["max_residual_wheel_momentum_nms"]))])
            if not np.isfinite(wheel).all():
                raise ValueError("nonfinite wheel momentum")
        except (KeyError, TypeError, ValueError):
            fail("DUMP_TELEMETRY_MISSING", "Нужны native Δv, расход и моменты на точных границах разгрузки", action)
            continue
        receipt.update(delta_v_icrf_m_s=change[:3].tolist(), delta_v_total_m_s=float(change[3]),
                       propellant_used_kg=float(change[4]), wheel_momenta_nms=wheel.tolist())
        delta_v = float(change[3] if p["delta_v_measure"] == "total" else np.linalg.norm(change[:3]))
        required = stabilization_after_dump(delta_v * 1000., policy=receipt['policy'])
        # Физическое правило остаётся вещественным. Repair получает ближайшую
        # допустимую длительность на сетке планирования, округлённую вверх.
        quantum = schedule.scenario.time_quantum_s
        scheduled = math.ceil((required - 1e-8) / quantum) * quantum
        durations[p["stabilization_goal_id"]] = scheduled
        receipt.update(delta_v_for_policy_mm_s=delta_v * 1000., required_stabilization_s=required,
                       scheduled_minimum_s=scheduled)
        wheel_ok = bool(np.all(abs(wheel) <= np.asarray(p["max_residual_wheel_momentum_nms"])))
        if not wheel_ok:
            fail("DUMP_NOT_COMPLETED", "Разгрузка не достигла заданного остаточного момента", action,
                 wheel.tolist(), p["max_residual_wheel_momentum_nms"])
        if stabilization is None:
            # Такое окончание разрешается structural checker только для prefix
            # ровно на конце dump. Последующих наблюдений в нём быть не может.
            receipt["pending_stabilization"] = True
            continue
        duration_ok = stabilization.duration_s + 1e-8 >= required
        if not duration_ok:
            fail("STABILIZATION_TOO_SHORT", "Длительность меньше требования по фактической native Δv", stabilization,
                 stabilization.duration_s, required)
        terminal = at(stabilization.get_end_s())
        try:
            rate = np.array([terminal["omega_" + a] for a in "xyz"], dtype=float)
            if not np.isfinite(rate).all():
                raise ValueError("nonfinite angular rate")
        except (KeyError, TypeError, ValueError):
            fail("STABILIZATION_TELEMETRY_MISSING", "Нет конечной native скорости после стабилизации", stabilization)
            continue
        rate_value = float(np.linalg.norm(rate))
        rate_ok = rate_value <= stabilization.parameters["max_angular_rate_rad_s"]
        if not rate_ok:
            fail("STABILIZATION_RATE", "Угловая скорость после стабилизации превышает допуск", stabilization,
                 rate_value, stabilization.parameters["max_angular_rate_rad_s"])
        receipt.update(actual_stabilization_s=stabilization.duration_s, final_angular_rate_rad_s=rate_value,
                       complete=wheel_ok and duration_ok and rate_ok, pending_stabilization=False)
    return errors, durations, measurements


def confirm_recovery_execution(schedule, executed, measurements):
    """После всех masks подтвердить пары и исключить науку после сорванного восстановления.

    Наведение и block constraints проверяются отдельно от импульса. Их отказ
    также причинный: достаточная длительность не восстанавливает управление.
    Pending dump в конце prefix ещё не должен иметь будущую стабилизацию.
    """
    confirmed = {action.goal_id for action in executed}
    cutoff = schedule.scenario.horizon_s
    errors, rejected_dumps = [], set()
    for recovery in sorted(measurements, key=lambda item: item["start_s"]):
        recovery["complete"] = bool(recovery["complete"] and
            recovery["stabilization_goal_id"] in confirmed and recovery["start_s"] < cutoff)
        if recovery["complete"]:
            continue
        rejected_dumps.add(recovery["dump_goal_id"])
        if recovery.get("pending_stabilization"):
            continue
        cutoff = min(cutoff, recovery["start_s"])
        errors.append(Violation(name=f"recovery-unconfirmed-{len(errors)}", code="DUMP_RECOVERY_NOT_CONFIRMED",
            message="После разгрузки не подтверждено восстановление; последующая наука исключена",
            activity_ids=[a.name for a in schedule.actions if a.goal_id in
                          (recovery["dump_goal_id"], recovery["stabilization_goal_id"])],
            time_range=[recovery["start_s"], schedule.scenario.horizon_s], causal_tags=["native_dump", "stabilization"]))
    return [a for a in executed if a.goal_id not in rejected_dumps and a.get_end_s() <= cutoff], errors
