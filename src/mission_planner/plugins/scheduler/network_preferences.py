"""L2, любой прибор: динамические мягкие связи GDS по текущему расписанию.

Физические функции предоставляет сценарный плагин L2/L3. Этот модуль только
подключает общий native контракт; не вводит моделей ресурсов или эвристик.
"""

from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.statistics import count_gds


def install_network_weights(problem, provider, *, version):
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
    if not hasattr(problem, 'set_network_weight_provider'):
        raise PlannerError('ENGINE_CAPABILITY_REQUIRED', 'Для динамических весов требуется GDS aps.6')

    def calculate(compiled, state):
        """Считать реальные вызовы, включая завершившиеся исключением."""
        count_gds(network_weight_provider_calls=1)
        return provider(compiled, state)

    problem.set_network_weight_provider(calculate, version)
