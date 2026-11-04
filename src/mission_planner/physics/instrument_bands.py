"""Приёмники КА/КРСДБ: явные RF/IF границы и проверка частот.

Это описание приёмников, а не численный движок; scientific engine не импортирует
C++ баланс ресурсов цифрового двойника. Defaults используются только фабрикой
новой конфигурации; расчёт и применение каталога читают сохранённые параметры.
"""

import math

from mission_planner.errors import PlannerError

RECEIVER_GROUPS = ('GP2', 'GP3', 'GP4', 'GP5')


def declared_receiver_groups(formatter):
    """Explicit generic payload groups; the existing radio profile keeps its defaults."""
    groups = formatter.get('receiver_groups', RECEIVER_GROUPS)
    if (not isinstance(groups, (list, tuple)) or not groups
            or any(not isinstance(name, str) or not name.strip() for name in groups)
            or len(set(groups)) != len(groups)):
        raise PlannerError('BAND_INVALID', 'Нужны уникальные непустые имена групп прибора')
    return tuple(groups)


def cryogenic_groups(resources):
    """A new payload explicitly declares its cold-chain dependencies, including []."""
    formatter = resources.get('formatter', {})
    if 'receiver_groups' in formatter and 'cryogenic_receiver_groups' not in resources:
        raise PlannerError('PHYSICAL_INPUT_MISSING', 'Новый прибор должен задать cryogenic_receiver_groups; [] означает отсутствие зависимости')
    result = resources.get('cryogenic_receiver_groups', ['GP4', 'GP5'])
    if (not isinstance(result, list) or any(not isinstance(name, str) for name in result)
            or len(result) != len(set(result)) or not set(result) <= set(declared_receiver_groups(formatter))):
        raise PlannerError('BAND_INVALID', 'Криогенные группы должны входить в объявленный состав прибора')
    return tuple(result)


def default_receiver_bands():
    """Новая независимая конфигурация по vision_svlbi §3; GP5 default 300–373 GHz."""
    return {name: {'rf_range_ghz': list(pair), 'max_bandwidth_hz': 4e9}
            for name, pair in zip(RECEIVER_GROUPS, ((33., 50.), (84., 116.), (211., 275.), (300., 373.)))}


def validate_receiver_bands(receivers):
    """Конечные положительные RF пределы и максимальная IF полоса, без fallback."""
    try:
        if not isinstance(receivers, dict) or not receivers or set(receivers) - set(RECEIVER_GROUPS):
            raise ValueError('receiver groups')
        for receiver in receivers.values():
            if not isinstance(receiver, dict) or set(receiver) != {'rf_range_ghz', 'max_bandwidth_hz'}:
                raise ValueError('receiver fields')
            limits, maximum = receiver['rf_range_ghz'], receiver['max_bandwidth_hz']
            if (not isinstance(limits, (list, tuple)) or len(limits) != 2
                    or any(type(x) not in (float, int) or not math.isfinite(x) for x in (*limits, maximum))
                    or not 0 < limits[0] < limits[1] or maximum <= 0
                    or any(not math.isfinite(x * 1e9) for x in limits)
                    or maximum > (limits[1] - limits[0]) * 1e9):
                raise ValueError('RF/IF limits')
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError('RECEIVER_CONFIGURATION_INVALID',
            'Нужны receiver_bands: GP2–GP5 с rf_range_ghz=[min,max] и положительной max_bandwidth_hz') from error
    return receivers


def validate_frequency(receivers, band, frequency_hz, bandwidth_hz=0.):
    """Полоса целиком внутри RF и не шире IF; нулевая ширина — измерение потока."""
    validate_receiver_bands(receivers)
    try:
        if (not isinstance(band, str) or band not in receivers
                or any(type(x) not in (float, int) or not math.isfinite(x) for x in (frequency_hz, bandwidth_hz))
                or frequency_hz <= 0 or bandwidth_hz < 0):
            raise ValueError('frequency/bandwidth')
        lower, upper = receivers[band]['rf_range_ghz']
        left, right = frequency_hz - bandwidth_hz / 2, frequency_hz + bandwidth_hz / 2
        if (not lower * 1e9 <= left <= right <= upper * 1e9
                or bandwidth_hz > receivers[band]['max_bandwidth_hz']
                or bandwidth_hz > 0 and left == right):
            raise ValueError('outside RF/IF')
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('BAND_INVALID', 'Частота/полоса вне явно заданных RF/IF границ приёмника', band=band) from error
