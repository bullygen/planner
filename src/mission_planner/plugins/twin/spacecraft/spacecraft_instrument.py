"""L3 spacecraft/svlbi: контракты приборов, отдельно от динамики корпуса.

БКНА не имеет собственного симулятора в SOAP. InstrumentAdapter проверяет
объявленные длительность/эксклюзивные ресурсы/геометрию; физическую точность
сканирования не обещает. Корпус при этом действительно удерживается SOAP.
"""

import math

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.sky_field import POSITION_ANGLE_FRAME
from mission_planner.physics.spacecraft.sky_field import field_axis_body


def validate_bkna_field(parameters):
    """Сохранённый вектор прибора обязан описывать то же небесное поле."""
    try:
        scan = parameters["instrument_contract"]["scan"]
        expected = field_axis_body(scan["center_icrf_rad"], scan["position_angle_rad"],
                                   parameters["target_quaternion_wxyz"])
        actual = np.asarray(scan["field_axis_body"], dtype=float)
        if (scan["position_angle_frame"] != POSITION_ANGLE_FRAME or actual.shape != (3,)
                or not np.allclose(actual, expected, rtol=0, atol=1e-10)):
            raise ValueError("field axis")
    except (KeyError, TypeError, ValueError, PlannerError) as error:
        raise PlannerError("INSTRUMENT_CONTRACT_INVALID", "Поле БКНА задаётся в ICRF: PA от севера к востоку; вектор корпуса должен соответствовать ориентации") from error


def pointing_reference(parameters, duration_s):
    """Функция ориентации body→ICRF: постоянная либо явная SLERP-траектория.

Опорные времена относительны началу наблюдения; экстраполяции нет. Между
опорами — кратчайшее вращение с постоянной скоростью, согласно SciPy Slerp.
Это требуемая траектория, а не модель исполнения системы управления.
"""
    try:
        initial = np.asarray(parameters["target_quaternion_wxyz"], dtype=float)
        tolerance = parameters["pointing_tolerance_rad"]
        if initial.shape != (4,) or not np.isfinite(initial).all() or not np.isclose(np.linalg.norm(initial), 1., atol=1e-8, rtol=0):
            raise ValueError("quaternion")
        if not 0 < tolerance < math.pi:
            raise ValueError("tolerance")
        target = Rotation.from_quat(initial, scalar_first=True)
        trajectory = parameters.get("attitude_trajectory")
        if trajectory is None:
            return lambda offset_s: target
        times = np.asarray(trajectory["offset_s"], dtype=float)
        quats = np.asarray(trajectory["quaternion_wxyz"], dtype=float)
        if (times.ndim != 1 or len(times) < 2 or quats.shape != (len(times), 4)
                or not np.isfinite(times).all() or not np.isfinite(quats).all()
                or times[0] != 0 or not math.isclose(times[-1], duration_s, abs_tol=1e-8, rel_tol=0)
                or np.any(np.diff(times) <= 0)
                or not np.allclose(np.linalg.norm(quats, axis=1), 1., atol=1e-8, rtol=0)):
            raise ValueError("trajectory")
        rotations = Rotation.from_quat(quats, scalar_first=True)
        if (target.inv() * rotations[0]).magnitude() > 1e-8:
            raise ValueError("initial quaternion")
        return Slerp(times, rotations)
    except (KeyError, TypeError, ValueError) as exc:
        raise PlannerError("POINTING_CONTRACT_INVALID", "Нужны единичные кватернионы, полный интервал траектории и положительный допуск") from exc


class InstrumentAdapter:
    """Контракты Single Dish и граница криовосстановления; не для antennaarray."""

    @staticmethod
    def validate(action):
        """Не заменять физику прибора одной командой ориентации SOAP."""
        if action.kind == 'cooling_recovery':
            raise PlannerError('COOLING_RECOVERY_UNSUPPORTED',
                'Встроенный SOAP twin не моделирует восстановление криосистемы: '
                'нужны отдельная модель теплового состояния, мощности и допуска приёмников')
        params = action.parameters
        if action.kind not in {"scan_bkna", "scan_spacecraft"}:
            return
        if not action.duration_s > 3600:
            raise PlannerError("SCAN_DURATION_INVALID", "Сканирование должно длиться более 60 min")
        pointing_reference(params, action.duration_s)
        if action.kind == "scan_spacecraft":
            try:
                rate = np.asarray(params["soap"]["velocity_rad_s"], dtype=float)
                limits = np.asarray(params["max_angular_rate_rad_s"], dtype=float)
                valid = (params["soap"]["kind"] == "scan" and params.get("attitude_trajectory") is not None
                         and rate.shape == limits.shape == (3,) and np.isfinite(rate).all()
                         and np.isfinite(limits).all() and np.all(limits > 0) and np.any(rate != 0)
                         and np.all(abs(rate) <= limits))
            except (KeyError, TypeError, ValueError):
                valid = False
            if not valid:
                raise PlannerError("SCAN_CONTRACT_INVALID", "Нужны SOAP scan, опорная траектория и пределы угловой скорости корпуса")
            return
        try:
            contract = params["instrument_contract"]
            scan = contract["scan"]
            limits = contract["duration_range_s"]
            valid = (contract["model"] == "duration_resource_contract" and bool(contract["provenance"])
                     and bool(contract["exclusive_resources"]) and "bkna" in contract["exclusive_resources"]
                     and set(contract["exclusive_resources"]) <= set(action.resources)
                     and len(limits) == 2 and all(math.isfinite(x) for x in limits)
                     and limits[0] <= action.duration_s <= limits[1]
                     and scan["trajectory"] and all(math.isfinite(scan[k]) for k in
                                                   ("height_rad", "width_rad", "position_angle_rad", "rate_rad_s"))
                     and scan["height_rad"] > 0 and scan["width_rad"] > 0 and scan["rate_rad_s"] > 0
                     and params["soap"]["kind"] == "stop" and params.get("attitude_trajectory") is None)
        except (KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            raise PlannerError("INSTRUMENT_CONTRACT_INVALID", "БКНА требует отдельный duration/resource contract и удержание корпуса")
        validate_bkna_field(params)
