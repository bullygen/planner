"""Процессный счётчик native вызовов: общий для всех потоков одного job.

Adapter вызывает порт непосредственно перед запуском вычислителя. В обычном Python
API без worker лимит не устанавливается; собственный controller может внедрить
реализацию тем же способом. Здесь нет зависимостей от приложения или web.
"""

_budget = None


def install_budget(budget):
    """Один worker child исполняет один job; threads разделяют его счётчик."""
    global _budget
    _budget = budget


def consume_simulator_call():
    """Validation и planning probes также являются реальными native запусками."""
    if _budget is not None:
        _budget.consume_simulator_call()


def check_budget():
    """Кооперативная граница дополняет принудительный внешний supervisor."""
    if _budget is not None:
        _budget.check()


def memory_budget_bytes():
    """Память выбранного задания; None для самостоятельного Python API без controller."""
    return int(_budget.limits["rss_bytes"]) if _budget is not None else None
