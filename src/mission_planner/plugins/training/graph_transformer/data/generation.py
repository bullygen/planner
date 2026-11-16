"""Training §§8/22: проверка объёма до создания instances и запуска моделей.

Число задач задаёт пользователь; ориентир v1 не является скрытым пределом.
Расчёт по семействам не перебирает задачи и не выделяет массив их размера.
"""

import math
from collections import Counter
from copy import deepcopy

from mission_planner.errors import PlannerError


def _parameter_slot(root, path):
    """Существующее числовое поле JSON: ключи словаря и целые индексы списка."""
    current = root
    try:
        for index, key in enumerate(path):
            if isinstance(current, dict) and isinstance(key, str):
                value = current[key]
            elif isinstance(current, list) and type(key) is int and 0 <= key < len(current):
                value = current[key]
            else:
                raise KeyError(key)
            if index == len(path) - 1:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError('target is not a finite number')
                return current, key
            current = value
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError('TRAINING_GENERATOR_INVALID', 'Путь диапазона должен выбирать существующее конечное число', path=path) from error
    raise PlannerError('TRAINING_GENERATOR_INVALID', 'Пустой путь диапазона')


def validate_parameters(family):
    """Проверить все диапазоны до фабрик/выделения graphs, без перебора instances."""
    parameters = family.get('parameters', [])
    if not isinstance(parameters, list):
        raise PlannerError('TRAINING_GENERATOR_INVALID', 'parameters должен быть списком диапазонов')
    used = set()
    for item in parameters:
        if not isinstance(item, dict) or set(item) - {'path', 'bounds', 'target', 'distribution'}:
            raise PlannerError('TRAINING_GENERATOR_INVALID', 'Неизвестные поля диапазона генератора')
        path, bounds = item.get('path'), item.get('bounds')
        target, distribution = item.get('target', 'config'), item.get('distribution', 'uniform')
        if (target != 'config' or distribution not in ('uniform', 'uniform_integer')
                or not isinstance(path, list) or not path
                or any(type(key) not in (int, str) or key == '' or type(key) is int and key < 0 for key in path)
                or not isinstance(bounds, list) or len(bounds) != 2):
            raise PlannerError('TRAINING_GENERATOR_INVALID', 'Нужны target, distribution, непустой path и две bounds')
        try:
            valid = all(type(value) in (int, float) and math.isfinite(value) for value in bounds)
            valid = valid and bounds[0] <= bounds[1]
            if distribution == 'uniform_integer':
                valid = valid and all(type(value) is int and -(2**63) <= value < 2**63 for value in bounds)
            else:
                valid = valid and math.isfinite(bounds[1] - bounds[0])
        except (ValueError, TypeError, OverflowError):
            valid = False
        if not valid:
            raise PlannerError('TRAINING_GENERATOR_INVALID', 'Неверные границы выбранного распределения')
        key = (target, *path)
        if any(key[:len(other)] == other or other[:len(key)] == key for other in used):
            raise PlannerError('TRAINING_GENERATOR_INVALID', 'Диапазоны одного объекта не должны перекрываться')
        used.add(key)
        if 'intent' in family:
            try:
                config = family['intent']['scenario']['config']
            except (KeyError, TypeError) as error:
                raise PlannerError('TRAINING_GENERATOR_INVALID', 'В intent отсутствует scenario.config') from error
            _parameter_slot(config, path)


def draw_parameters(family, rng):
    """Равномерный план экспериментов: continuous или включительный integer.

Это диапазоны проектных входов, не вероятностная модель физических ошибок.
Один порядок draw сохраняется независимо от назначения параметра.
"""
    draws = []
    for item in family.get('parameters', []):
        lower, upper = item['bounds']
        integer = item.get('distribution', 'uniform') == 'uniform_integer'
        value = int(rng.integers(lower, upper, endpoint=True)) if integer else float(rng.uniform(lower, upper))
        draws.append({'target': item.get('target', 'config'), 'path': list(item['path']),
                      'bounds': list(item['bounds']), 'value': value,
                      'distribution': 'uniform_integer_design_range' if integer else 'uniform_design_range'})
    return draws


def apply_parameters(root, draws, target, *, copy_inputs=True):
    """Копировать template; собственный config нового instance можно менять на месте.

    copy_inputs=False не создаёт ещё одну полную копию уже восстановленного
    физического входа. Этот режим предназначен только для нового instance.
    """
    result = deepcopy(root) if copy_inputs else root
    for item in draws:
        if item['target'] == target:
            parent, key = _parameter_slot(result, item['path'])
            parent[key] = item['value']
    return result


def generation_size(configuration):
    """Проверить бюджет/family/split/seed и вернуть точные заданные количества."""
    if not isinstance(configuration, dict):
        raise PlannerError('TRAINING_GENERATOR_INVALID', 'generation должен быть объектом')
    from mission_planner.plugins.training.graph_transformer.data.version_policy import validate_policy
    validate_policy(configuration.get('version_policy'))
    maximum, families = configuration.get('max_instances'), configuration.get('families')
    if type(maximum) is not int or maximum < 1:
        raise PlannerError('TRAINING_BUDGET', 'max_instances должен быть положительным целым')
    if not isinstance(families, list) or not families:
        raise PlannerError('TRAINING_SPLIT_INVALID', 'Нужен непустой список семейств')
    counts, splits = {}, Counter()
    for row in families:
        if not isinstance(row, dict):
            raise PlannerError('TRAINING_SPLIT_INVALID', 'Семейство должно быть объектом')
        name, split, count, seed = (row.get(key) for key in ('family_id', 'split', 'instances', 'seed'))
        if not isinstance(name, str) or not name or name in counts:
            raise PlannerError('TRAINING_SPLIT_INVALID', 'Нужны уникальные непустые family_id')
        if split not in ('train', 'validation', 'test', 'ood_test'):
            raise PlannerError('TRAINING_SPLIT_INVALID', 'Неизвестное разбиение dataset', family=name)
        if type(count) is not int or count < 1:
            raise PlannerError('TRAINING_BUDGET', 'instances должен быть положительным целым', family=name)
        if type(seed) is not int or seed < 0:
            raise PlannerError('TRAINING_GENERATOR_INVALID', 'seed должен быть неотрицательным целым', family=name)
        validate_parameters(row)
        counts[name] = count
        splits[split] += count
    total = sum(counts.values())
    if total > maximum:
        raise PlannerError('TRAINING_BUDGET', 'Количество instances превышает явный бюджет',
                           requested=total, max_instances=maximum)
    return {'instance_count': total, 'family_counts': counts, 'split_counts': dict(splits)}


def validate_inputs(configuration):
    """Validate every explicit prototype before generating or publishing any instance."""
    from mission_planner.domain import ExperimentIntent
    for row in configuration['families']:
        if 'intent' not in row or any(key in row for key in ('scenario', 'options')):
            raise PlannerError('TRAINING_INPUT_REQUIRED', 'Семейство требует явный intent; готовые сценарии не выбираются',
                               family=row['family_id'])
        ExperimentIntent.from_dict(row['intent'])
