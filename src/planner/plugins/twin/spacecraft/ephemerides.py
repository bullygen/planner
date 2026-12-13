"""Траектория из подтверждённого SOAP-ответа для другого физического исполнителя."""

from planner.domain import TwinRunResult
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError
from planner.physics.spacecraft.trajectory import SampledTrajectory
from planner.physics.units import convert_value


def trajectory_from_execution(execution, *, max_gap_s):
    """Прочитать настоящие положения/скорости L3, без повторного расчёта орбиты.

    Неподтверждённый результат, неизвестная система, разрыв или импульс не
    превращаются в гладкую траекторию. Применяется только к контракту SOAP.
    """
    if (
        not isinstance(execution, TwinRunResult)
        or not execution.success
        or execution.schedule.scenario.scenario not in {"spacecraft", "svlbi"}
    ):
        raise PlannerError(
            "TRAJECTORY_EXECUTION_REQUIRED", "Нужен подтверждённый результат исполнения аппарата"
        )
    return _native_trajectory(execution, max_gap_s=max_gap_s)


def _native_trajectory(execution, *, max_gap_s):
    """Проверить нативный ответ SOAP до использования орбиты для сопровождения."""
    require_checked(execution.schedule)
    from planner.domain.simulation import native_result_view
    native = native_result_view(execution.provenance.get("soap_result"))
    if not isinstance(native, dict) or native.get("ok") is not True or native.get("status") != "SUCCESS":
        raise PlannerError(
            "TRAJECTORY_EXECUTION_REQUIRED", "Нет подтверждённого ответа SOAP для этой траектории"
        )
    return trajectory_from_telemetry(
        execution.schedule,
        execution.telemetry,
        execution.telemetry_units,
        max_gap_s=max_gap_s,
        provenance={
            "execution_name": execution.name,
            "schedule_hash": schedule_hash(execution.schedule),
            "measurement_source": "SOAP ephemeris; geometric same-time positions",
            "interpolation": "cubic Hermite; interpolation error not certified",
        },
    )


def trajectory_from_telemetry(schedule, telemetry, units, *, max_gap_s, provenance=None):
    """Прочитать числовую геометрию; сама таблица не подтверждает успех исполнения.

    Используется также для сверки повторного native rollout с орбитой,
    по которой приёмник разрешил контакт.
    """
    if schedule.scenario.config.get("orientation", {}).get("frame") != "geometric_ICRF":
        raise PlannerError(
            "TRAJECTORY_FRAME_UNSUPPORTED", "Результат должен объявлять геометрическую систему SOAP"
        )
    if any(action.parameters.get("soap", {}).get("kind") == "dump" for action in schedule.actions):
        raise PlannerError(
            "TRAJECTORY_MANEUVER_UNSUPPORTED", "Для импульсов нужны отдельные участки до и после события"
        )
    rows = [row for row in telemetry if row.get("table") == "ephemeris"]
    try:
        positions = [
            [
                convert_value(
                    row["coord_" + axis],
                    units.get("coord_" + axis),
                    "m",
                    field="coord_" + axis,
                )
                for axis in "xyz"
            ]
            for row in rows
        ]
        velocities = [
            [
                convert_value(
                    row["vel_" + axis],
                    units.get("vel_" + axis),
                    "m/s",
                    field="vel_" + axis,
                )
                for axis in "xyz"
            ]
            for row in rows
        ]
        offsets = [convert_value(row["time_s"], units.get("time_s"), "s", field="time_s") for row in rows]
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError(
            "TRAJECTORY_TELEMETRY_INVALID", "Нужны положения, скорости и явные единицы эфемериды"
        ) from error
    return SampledTrajectory(
        epoch_utc=schedule.scenario.epoch_utc,
        offsets_s=offsets,
        positions_m=positions,
        velocities_m_s=velocities,
        frame="geometric_ICRF",
        max_gap_s=max_gap_s,
        provenance=provenance,
    )
