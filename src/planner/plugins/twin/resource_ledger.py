"""Отчёт потоковых ресурсных проверок; без модели какого-либо прибора.

Плагин определяет свои ряды, ограничения и coverage. Наземная сеть не обязана
подключать батарею, тепловой узел или native resource_core космического аппарата.
"""

LEDGER_FORMAT = "resource-ledger-result-1.0"


def ledger_report(status, final_state, summary, coverage, units, violations):
    """Единственное представление результата для расчёта и публикации."""
    return {"schema_version": LEDGER_FORMAT, "status": status, "validity_scope": "model_feasible",
            "model_fidelity": "resource_balance", "final_state": final_state, "summary": summary,
            "coverage": coverage, "units": units, "violations": violations}


def ledger_schema():
    """Общая схема не перечисляет ресурсы или приборы; их объявляет сам плагин."""
    return {"type": "object", "required": ["schema_version", "status", "validity_scope", "model_fidelity",
                                           "final_state", "summary", "coverage", "units", "violations"],
            "properties": {"schema_version": {"const": LEDGER_FORMAT},
                           "status": {"enum": ["VALID", "INVALID", "UNKNOWN", "NOT_AVAILABLE"]},
                           "validity_scope": {"const": "model_feasible"}, "model_fidelity": {"const": "resource_balance"},
                           **{name: {"type": "object"} for name in ("final_state", "summary", "coverage", "units")},
                           "violations": {"type": "array"}}}
