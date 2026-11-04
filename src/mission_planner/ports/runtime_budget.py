"""Процессный счётчик native вызовов: общий для всех потоков одного job.

Adapter вызывает порт непосредственно перед запуском вычислителя. В обычном Python
API без worker лимит не устанавливается; собственный controller может внедрить
реализацию тем же способом. Здесь нет зависимостей от приложения или web.
"""

from contextlib import contextmanager

from mission_planner.errors import PlannerError

_budget = None


def install_budget(budget):
    """Один worker child исполняет один job; threads разделяют его счётчик."""
    global _budget
    _budget = budget


@contextmanager
def budget_scope(budget):
    """Restore the surrounding budget, and never reset an active job's counters."""
    previous = _budget
    if previous is not None and previous.limits != budget.limits:
        raise PlannerError('COMPUTE_BUDGET_CONTEXT', 'Вложенный расчёт требует другой бюджет; нужен отдельный job')
    active = previous if previous is not None else budget
    install_budget(active)
    try:
        yield active
    finally:
        install_budget(previous)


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
