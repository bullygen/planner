"""Описание физических объектов подготовленного входа доверенным Python-модулем.

Это граница связывания данных. Она не запускает планирование и симуляторы.
"""
import inspect
import json
import math
from copy import deepcopy
from datetime import datetime

from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def adapters(plugins):
    """Проверить объявления и собрать их без исполнения пользовательских функций."""
    from planner.ports import SystemInputAdapter
    from planner.domain import DataProduct, ExperimentIntent
    result = {}
    for plugin in plugins:
        if not isinstance(plugin.system_inputs, tuple):
            raise PlannerError('SYSTEM_INPUT_ADAPTER_INVALID', 'Нужен кортеж описателей входов')
        for adapter in plugin.system_inputs:
            if (not isinstance(adapter, SystemInputAdapter) or not isinstance(adapter.name, str)
                    or not adapter.name.strip() or adapter.name in result
                    or adapter.input_type not in (DataProduct, ExperimentIntent)
                    or not callable(getattr(adapter.input_type, 'from_dict', None))
                    or not callable(adapter.describe) or inspect.iscoroutinefunction(adapter.describe)
                    or any(not isinstance(values, tuple) or any(not isinstance(v, str) or not v for v in values)
                           for values in (adapter.scenarios, adapter.formats))):
                raise PlannerError('SYSTEM_INPUT_ADAPTER_INVALID', 'Нужны уникальное имя, тип входа и функция описания')
            try:
                inspect.signature(adapter.describe).bind(None)
                if adapter.prepare is not None:
                    if not callable(adapter.prepare) or inspect.iscoroutinefunction(adapter.prepare):
                        raise ValueError('prepare')
                    inspect.signature(adapter.prepare).bind(None, None)
            except (TypeError, ValueError) as error:
                raise PlannerError('SYSTEM_INPUT_ADAPTER_INVALID', 'Нужны describe(input) и необязательная prepare(input, context)') from error
            result[adapter.name] = adapter
    return result


def _matches(adapter, source):
    return (isinstance(source, adapter.input_type)
            and (not adapter.scenarios or getattr(getattr(source, 'scenario', None), 'scenario', None) in adapter.scenarios)
            and (not adapter.formats or getattr(source, 'format_id', None) in adapter.formats))


def selected_adapter(plugins, source, adapter_id=None):
    """Выбрать единственный подходящий описатель либо явно указанный установленный."""
    available = adapters(plugins)
    if adapter_id is not None:
        adapter = available.get(adapter_id)
        if adapter is None or not _matches(adapter, source):
            raise PlannerError('SYSTEM_INPUT_ADAPTER_UNAVAILABLE', 'Описатель не поддерживает выбранный вход')
        return adapter
    matches = [adapter for adapter in available.values() if _matches(adapter, source)]
    if len(matches) != 1:
        raise PlannerError('SYSTEM_INPUT_ADAPTER_UNAVAILABLE', 'Нужен один подходящий описатель входа',
                           candidates=[adapter.name for adapter in matches])
    return matches[0]


def adapter_identity(adapter):
    """Та же идентичность функции файла/блокнота, что у стандартного Module."""
    from planner.runtime.engines.implementation import _function_identity
    return _function_identity(adapter.describe)


def validated_description(value):
    """Проверить конечные JSON-данные, общую шкалу времени и уникальные объекты."""
    try:
        json.dumps(value, allow_nan=False)
        if not isinstance(value, dict) or set(value) != {'clock', 'objects'} or not isinstance(value['objects'], list):
            raise ValueError('description')
        clock = value['clock']
        if clock is not None:
            if not isinstance(clock, dict) or set(clock) != {'epoch_utc', 'horizon_s'}:
                raise ValueError('clock')
            epoch = datetime.fromisoformat(clock['epoch_utc'])
            horizon = clock['horizon_s']
            if (epoch.utcoffset() is None or epoch.utcoffset().total_seconds() != 0
                    or type(horizon) not in (int, float) or not math.isfinite(horizon) or horizon <= 0):
                raise ValueError('clock')
        seen = set()
        for item in value['objects']:
            required = {'id', 'title', 'roles', 'stateful', 'identity'}
            if (not isinstance(item, dict) or not required <= set(item)
                    or set(item) - required - {'state_owner_id', 'state_sources'}
                    or not isinstance(item['id'], str) or not item['id'].strip() or item['id'] in seen
                    or not isinstance(item['title'], str) or not item['title'].strip()
                    or type(item['stateful']) is not bool or not isinstance(item['identity'], dict)
                    or not isinstance(item['roles'], list) or not item['roles']
                    or any(not isinstance(role, str) or not role for role in item['roles'])
                    or len(set(item['roles'])) != len(item['roles'])
                    or (item['stateful'] and clock is None)):
                raise ValueError('objects')
            seen.add(item['id'])
            if 'state_sources' in item:
                from planner.domain.simulation.state_sources import validate_state_sources
                validate_state_sources(item['state_sources'])
                if item['state_sources'] and not (item['stateful'] or item.get('state_owner_id')):
                    raise ValueError('stateless source')
        objects = {item['id']: item for item in value['objects']}
        for item in value['objects']:
            if 'state_owner_id' not in item:
                continue
            owner = item['state_owner_id']
            if (not isinstance(owner, str) or owner not in objects or item['stateful']
                    or not objects[owner]['stateful'] or clock is None):
                raise ValueError('state owner')
    except (TypeError, ValueError, KeyError, OverflowError, RecursionError) as error:
        raise PlannerError('SYSTEM_INPUT_DESCRIPTION_INVALID', 'Нужны часы и уникальные объекты с ролями и идентичностью') from error
    return deepcopy(value)


def describe_system_input(plugins, source, *, adapter_id=None):
    """Получить каталог объектов, сохраняя исходный объект и физические неизвестные."""
    return describe_with_adapter(selected_adapter(plugins, source, adapter_id), source)


def describe_with_adapter(adapter, source):
    """Verify compatibility for both a selected adapter and a restored binding."""
    if not _matches(adapter, source):
        raise PlannerError('SYSTEM_INPUT_ADAPTER_UNAVAILABLE', 'Описатель не поддерживает выбранный вход')
    supplied = adapter.input_type.from_dict(source.to_dict())
    before = digest(supplied.to_dict())
    description = validated_description(adapter.describe(supplied))
    if digest(supplied.to_dict()) != before:
        raise PlannerError('SYSTEM_INPUT_CHANGED', 'Описатель изменил переданный вход')
    return {'adapter': adapter.name, 'implementation': adapter_identity(adapter),
            'input_type': type(source).__name__, **description,
            'scope': 'Идентичность объектов и часы входа; физическая исполнимость не проверена.'}
