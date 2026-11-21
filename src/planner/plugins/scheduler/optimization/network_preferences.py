"""L2, любой прибор: динамические мягкие связи GDS по текущему расписанию.

Физические функции предоставляет сценарный плагин L2/L3. Этот модуль только
подключает общий native контракт; не вводит моделей ресурсов или эвристик.
"""

from planner.errors import PlannerError
from planner.plugins.scheduler.optimization.statistics import count_gds


def install_network_weights(problem, provider, *, version, capture=None):
    """Подключить функцию (compiled, binary_state) → gds.NetworkWeights.

    Callback получает все выбранные нейроны, в том числе промежуточные строки
    с нулём или несколькими размещениями. Провайдер явно определяет обработку
    таких состояний; их нельзя молча превращать в исполнимый физический план.
    Ошибка модели прерывает поиск и сохраняет диагностику вызовов.
    """
    if provider is None:
        return
    if not callable(provider) or not isinstance(version, str) or not version.strip():
        raise PlannerError('NETWORK_WEIGHT_PROVIDER_INVALID', 'Нужны функция весов и версия её реализации')

    def calculate(compiled, state):
        """Считать реальные вызовы, включая завершившиеся исключением."""
        count_gds(network_weight_provider_calls=1)
        weights = provider(compiled, state)
        if capture is not None:
            from planner.plugins.scheduler.optimization.search_view import capture_weights
            capture_weights(capture, compiled, state, weights)
        return weights

    problem.set_network_weight_provider(calculate, version)
