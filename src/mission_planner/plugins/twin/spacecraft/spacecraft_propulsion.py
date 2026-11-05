"""L3 spacecraft/svlbi: расход топлива только из native телеметрии SOAP.

К антенной сети модуль не относится. Здесь нет оценки расхода по длительности
разгрузки: cumulative kg поступают из результата Python SoapAdapter.
"""

import math

import numpy as np

from mission_planner.domain import Violation
from mission_planner.errors import PlannerError


def native_propellant_history(schedule, telemetry):
    """Точки расхода и интерполятор остатка; непокрытый хвост возвращает None.

    Линейная интерполяция cumulative mass действует только между native шагами.
    Их границы добавляются в ресурсную сетку. В начальной точке расход равен 0.
    """
    engines = schedule.scenario.config["soap_payload"].get("control_systems", {}).get("pulse_engines", {})
    requested = bool(engines.get("count")) or any(a.parameters.get("soap", {}).get("kind") == "dump" for a in schedule.actions)
    if not requested:
        return None
    if any("propellant_flow_kg_s" in a.parameters for a in schedule.actions):
        raise PlannerError("PROPELLANT_DOUBLE_COUNT", "При native двигателях/разгрузке удалите ручной propellant_flow_kg_s")
    initial = float(schedule.scenario.config["resources"]["initial_propellant_kg"])
    if engines.get("count"):
        onboard = sum(float(e["propellant_mass_kg"]) for e in engines["parameters"])
        if not math.isclose(onboard, initial, abs_tol=1e-9, rel_tol=0):
            raise PlannerError("PROPELLANT_INITIAL_MISMATCH", "Ресурсный запас должен совпадать с суммой native баков", native_kg=onboard, resource_kg=initial)
    rows = [r for r in telemetry or [] if r.get("table") == "telemetry"]
    horizon = schedule.scenario.horizon_s
    errors = []

    def fail(message):
        errors.append(Violation(name="native-propellant", code="PROPELLANT_TELEMETRY_INVALID", severity="unknown", message=message,
                                time_range=[0., horizon], causal_tags=["native_propulsion"]))

    valid = bool(rows and all("propellant_used_kg" in r and "time_s" in r for r in rows))
    if valid:
        try:
            moments = np.asarray([r["time_s"] for r in rows], dtype=float)
            consumed = np.asarray([r["propellant_used_kg"] for r in rows], dtype=float)
            valid = bool(np.isfinite(moments).all() and np.isfinite(consumed).all() and np.all(np.diff(moments) > 0)
                         and moments[0] >= 0 and moments[-1] <= horizon + 1e-6
                         and np.all(consumed >= 0) and np.all(consumed <= initial + 1e-9) and np.all(np.diff(consumed) >= -1e-12))
        except (TypeError, ValueError):
            valid = False
    if not valid:
        fail("SOAP не дал конечную монотонную телеметрию расхода топлива")
        return {"edges": [], "remaining": lambda t: initial if t == 0 else None, "violations": errors}
    moments = np.minimum(moments, horizon)
    if moments[0] > 0:
        moments, consumed = np.r_[0., moments], np.r_[0., consumed]
    elif consumed[0] != 0:
        fail("Начальный native расход топлива должен быть нулевым")
        return {"edges": [], "remaining": lambda t: initial if t == 0 else None, "violations": errors}
    if moments[-1] < horizon - 1e-6:
        fail("Телеметрия топлива не покрывает конец причинного прогона")

    def remaining(t):
        return float(initial - np.interp(t, moments, consumed)) if t <= moments[-1] + 1e-6 else None

    return {"edges": moments.tolist(), "remaining": remaining, "violations": errors}
