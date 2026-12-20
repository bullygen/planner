"""Измерение входов вычислительных методов, без зависимостей от модели и MSB.

Плагин явно декорирует полный simulate_nominal или generate. Дешёвые проверки
переходов не являются полными прогнозами. Scope хранит только суммы; вложенные
scope получают каждое событие, другие потоки/async contexts изолированы.
"""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock

from planner.errors import PlannerError

_ACTIVE = ContextVar('aps_execution_measurements', default=())
_METHODS = ContextVar('aps_measured_methods', default=frozenset())
STAGES = ('l3_simulator_calls', 'l4_synthetic_runs')


def _check_stage(stage):
    if stage not in STAGES:
        raise PlannerError('MEASUREMENT_STAGE_INVALID', 'Неизвестный измеряемый этап', stage=stage)


class _Counts(dict):
    """Атомарное сложение также при явном переносе scope в несколько потоков."""

    def __init__(self):
        super().__init__((stage, Counter()) for stage in STAGES)
        self.lock = Lock()

    def add(self, stage, field):
        with self.lock:
            self[stage][field] += 1


@contextmanager
def measure_engine_calls():
    """Считать реальные входы методов, включая исключения, без хранения outputs."""
    counts = _Counts()
    token = _ACTIVE.set((*_ACTIVE.get(), counts))
    try:
        yield counts
    finally:
        _ACTIVE.reset(token)


def measured_engine_method(stage):
    """Маркер поддержки счётчика и граница одного полного вызова плагина.

Декорированные вызовы super из переопределённого метода одного экземпляра считаются одним входом.
Вызовы разных экземпляров учитываются отдельно. Внутренняя параллельная работа
плагина не трактуется как дополнительные входы его публичного метода.
"""
    _check_stage(stage)

    def decorate(method):
        @wraps(method)
        def call(self, *args, **kwargs):
            active = _ACTIVE.get()
            key = (id(self), stage)
            if not active or key in _METHODS.get():
                return method(self, *args, **kwargs)
            token = _METHODS.set(_METHODS.get() | {key})
            for counts in active:
                counts.add(stage, 'attempts')
            try:
                result = method(self, *args, **kwargs)
                for counts in active:
                    counts.add(stage, 'returned')
                    if stage == 'l3_simulator_calls' and getattr(result, 'success', None) is False:
                        counts.add(stage, 'unsuccessful_forecasts')
                return result
            except BaseException:
                for counts in active:
                    counts.add(stage, 'exceptions')
                raise
            finally:
                _METHODS.reset(token)

        call.__aps_measured_stage__ = stage
        return call
    return decorate


def measured_engine_adapter(stage):
    """Прозрачная обёртка функции: не считать заново уже измеренный вложенный движок.

    Если внешняя библиотека не имеет наших измерителей, вход адаптера учитывается
    один раз. Несколько реально вызванных вложенных движков сохраняют свои счётчики.
    """
    _check_stage(stage)
    def decorate(method):
        @wraps(method)
        def call(self, *args, **kwargs):
            active = _ACTIVE.get()
            if not active:
                return method(self, *args, **kwargs)
            result, raised = None, True
            with measure_engine_calls() as nested:
                try:
                    result = method(self, *args, **kwargs)
                    raised = False
                    return result
                finally:
                    if not nested[stage]['attempts']:
                        for counts in active:
                            counts.add(stage, 'attempts')
                            counts.add(stage, 'exceptions' if raised else 'returned')
                            if not raised and stage == 'l3_simulator_calls' and getattr(result, 'success', None) is False:
                                counts.add(stage, 'unsuccessful_forecasts')
        call.__aps_measured_stage__ = stage
        return call
    return decorate
