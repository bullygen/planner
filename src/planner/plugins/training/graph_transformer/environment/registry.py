"""Training: подключение graph/action и снимка входа из установленных plugins.

Здесь нет списка приборов. Новый адаптер объявляется в ApplicationPlugin;
проект выбирает snapshot ID, но не Python путь или произвольный импорт.
"""

from functools import lru_cache

from planner.domain import ScheduleCandidate
from planner.errors import PlannerError
from planner.runtime.extensions import installed_plugins

_installed = lru_cache(maxsize=1)(installed_plugins)


def training_domain(snapshot, *, plugins=None):
    """Единственный поставщик текущей graph/action схемы; неизвестный не угадывается."""
    plugins = _installed() if plugins is None else plugins
    matches = [plugin.training_domains[snapshot] for plugin in plugins if snapshot in plugin.training_domains]
    if len(matches) != 1:
        raise PlannerError('TRAINING_DOMAIN_UNSUPPORTED', 'Нужен единственный установленный учебный адаптер', snapshot=snapshot)
    adapter = matches[0]
    required = ('input_bindings', 'build_graph', 'initial_features', 'measured_features', 'hard_mask', 'teacher', 'check_plan')
    if (not isinstance(getattr(adapter, 'VERSION', None), str) or not adapter.VERSION
            or not isinstance(getattr(adapter, 'perturbation_generator_id', None), str)
            or any(not callable(getattr(adapter, name, None)) for name in required)):
        raise PlannerError('TRAINING_DOMAIN_INVALID', 'Адаптер не реализует input/graph/action/teacher контракт', snapshot=snapshot)
    return adapter


def check_plan(planner, schedule):
    """Структурную проверку после чтения/изменения выполняет адаптер прибора."""
    snapshot = schedule.snapshot.domain
    adapter = training_domain(snapshot, plugins=planner.registry.application_plugins())
    result = adapter.check_plan(planner, schedule)
    if not isinstance(result, ScheduleCandidate) or result.snapshot.domain != snapshot:
        raise PlannerError('TEACHER_CONTRACT_INVALID', 'Checker должен вернуть ScheduleCandidate того же прибора')
    return result
