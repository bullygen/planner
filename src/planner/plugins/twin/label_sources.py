"""Общий L3 контракт происхождения учебных величин; без списка приборов.

Twin публикует provenance.label_sources. Объявляются только осмысленные
числовые величины; весь остальной final_state сохраняется как диагностика.
"""

from copy import deepcopy
import math

from planner.errors import PlannerError


def origin(producer, quantity, unit, fidelity):
    """Версия/файлы находятся в паспорте исполнения, здесь — стабильный смысл."""
    return {'producer': producer, 'quantity': quantity, 'unit': unit, 'fidelity': fidelity}


def empty_sources():
    return {'schema_version': 'physical-label-sources-1.0', 'state': {}, 'execution': {}, 'telemetry': {}}


def field_value(value, path):
    """Пройти явный JSON путь; точки в ключах не интерпретируются как разделители."""
    for key in path:
        if isinstance(value, dict) and isinstance(key, str) and key in value:
            value = value[key]
        elif isinstance(value, list) and type(key) is int and 0 <= key < len(value):
            value = value[key]
        else:
            raise PlannerError('PHYSICAL_LABEL_PATH_INVALID', 'Объявленное поле отсутствует в результате', path=path)
    return value


def field_name(path):
    """Читаемое имя; точный путь с ключами/индексами всегда хранится отдельно."""
    return ''.join((f'[{key}]' if type(key) is int else ('.' if i else '') + key)
                   for i, key in enumerate(path))


def state_field(target, state, path, descriptor):
    """Экспорт явно выбранного скаляра/вектора; null и bool не являются regression labels."""
    try:
        value = field_value(state, path)
    except PlannerError:
        return  # Условная величина не вычислялась в этом результате.

    def add(value, location):
        if isinstance(value, list):
            for index, item in enumerate(value):
                add(item, [*location, index])
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if not math.isfinite(value):
                raise PlannerError('PHYSICAL_LABEL_VALUE_INVALID', 'Физическая метка должна быть конечной', path=location)
            name = field_name(location)
            if name in target:
                raise PlannerError('LABEL_NAME_COLLISION', 'Два поля имеют одно имя учебной метки', name=name)
            target[name] = {**deepcopy(descriptor), 'path': location}
    add(value, list(path))
