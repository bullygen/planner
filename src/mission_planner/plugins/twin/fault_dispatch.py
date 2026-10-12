"""Общий L3 контракт именованных воздействий; модели предоставляет выбранный twin.

Модуль не перечисляет приборы или типы отказов. Новый плагин возвращает свой
адаптер через failure_model(); JSON выбирает только описанные этим адаптером типы.
"""

from mission_planner.errors import PlannerError


def selected_model(scenario, registry):
    """Получить адаптер установленного twin; входной JSON не импортирует код."""
    twin = registry.resolve('twin', scenario)
    factory = getattr(twin, 'failure_model', None)
    if not callable(factory):
        raise PlannerError('FAULT_MODEL_NOT_AVAILABLE', 'Выбранный twin не предоставляет именованные модели отказов')
    model = factory()
    if not all(callable(getattr(model, name, None)) for name in
               ('validate_named_failures', 'apply_failures', 'failure_catalogue')):
        raise PlannerError('FAULT_MODEL_CONTRACT_INVALID', 'Модель отказов должна предоставлять проверку, применение и каталог')
    return model


def validate_faults(scenario, registry, configuration, *, schedule=None):
    """Отсутствие именованных отказов не требует этого необязательного контракта."""
    if any(stratum.get('failures') for stratum in configuration.get('fault_strata', [])):
        selected_model(scenario, registry).validate_named_failures(scenario, registry, configuration, schedule=schedule)
