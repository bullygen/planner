"""Общий протокол потоковых ресурсных проверок; без модели какого-либо прибора.

Плагин определяет свои ряды, ограничения и coverage. Наземная сеть не обязана
подключать батарею, тепловой узел или native resource_core космического аппарата.
"""

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol

from mission_planner.errors import PlannerError


@dataclass(frozen=True)
class ResourceLedgerReport:
    """Сводка модели, ограниченная страница нарушений и факт полноты проверки."""

    status: str
    final_state: dict
    summary: dict
    coverage: dict
    units: dict
    violations: tuple[dict, ...]

    def to_dict(self):
        """Не выдавать успешный баланс за проверку динамики или сертификат прибора."""
        result = deepcopy({"schema_version": "resource-ledger-result-1.0", "status": self.status,
                         "validity_scope": "model_feasible", "model_fidelity": "resource_balance",
                         "final_state": self.final_state, "summary": self.summary, "coverage": self.coverage,
                         "units": self.units, "violations": list(self.violations)})
        if self.status not in {"VALID", "INVALID", "UNKNOWN", "NOT_AVAILABLE"}:
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Неизвестный статус ledger")
        try:
            for _ in json.JSONEncoder(allow_nan=False).iterencode(result):
                pass
        except (ValueError, TypeError, OverflowError) as error:
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Отчёт должен содержать конечные JSON данные") from error
        return result


def ledger_schema():
    """Общая схема не перечисляет ресурсы или приборы; их объявляет сам плагин."""
    return {"type": "object", "required": ["schema_version", "status", "validity_scope", "model_fidelity",
                                           "final_state", "summary", "coverage", "units", "violations"],
            "properties": {"schema_version": {"const": "resource-ledger-result-1.0"},
                           "status": {"enum": ["VALID", "INVALID", "UNKNOWN", "NOT_AVAILABLE"]},
                           "validity_scope": {"const": "model_feasible"}, "model_fidelity": {"const": "resource_balance"},
                           **{name: {"type": "object"} for name in ("final_state", "summary", "coverage", "units")},
                           "violations": {"type": "array"}}}


class ResourceLedger(Protocol):
    """Одна временная ось модели; sink принимает завершённую строку всех ресурсов."""

    def evaluate(self, schedule, *, sample_sink: Callable[[dict], None] | None = None,
                 violation_sink: Callable[[dict], None] | None = None,
                 control_check: Callable[[], None] | None = None) -> ResourceLedgerReport: ...
