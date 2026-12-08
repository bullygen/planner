"""Общая диагностика отсечки прогноза; физическое состояние предоставляет L3."""

from planner.domain import Violation


def termination_violation(event):
    """Прерывание прогноза не утверждает физическую остановку оборудования."""
    abort = event["phase"] == "abort"
    return Violation(name="routine-termination", code="1069_ROUTINE_ABORT" if abort else "1087_ROUTINE_PRECONDITION",
        message="Сработало условие завершения прогноза" if abort else "Не выполнено предусловие процедуры",
        activity_ids=[event["action_id"]], time_range=[event["time_s"], event["time_s"]],
        observed=dict(event), causal_tags=["routine_condition", "forecast_terminated"])


def before_cut(row, at_s):
    """Сводка интервала с состоянием на его конце не переносится в прошлое."""
    return row.get("time_s", float("inf")) <= at_s and row.get("end_s", at_s) <= at_s
