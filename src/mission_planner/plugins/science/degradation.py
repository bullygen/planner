"""Общий L4 → L1 контракт потерь в объявленных научных метриках.

Пара сравнивает исходный план и реализацию отказа при одном seed наблюдений.
Модуль не определяет science score прибора, не складывает разные размерности
и не заменяет отсутствие научного результата нулём или потерей экспозиции.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value, physical_unit


def validate_comparisons(configuration):
    """Имена задают отдельные оси L1; направление относится к исходной метрике."""
    specs = configuration.get('science_degradation', [])
    if not isinstance(specs, list):
        raise PlannerError('SCIENCE_DEGRADATION_INVALID', 'science_degradation должен быть списком')
    names = set()
    for spec in specs:
        if (not isinstance(spec, dict) or set(spec) != {'name', 'metric', 'direction', 'unit'}
                or any(not isinstance(spec.get(key), str) or not spec[key].strip() for key in ('name', 'metric'))
                or spec['name'] in names or spec.get('direction') not in ('min', 'max')):
            raise PlannerError('SCIENCE_DEGRADATION_INVALID', 'Нужны уникальное name, metric, direction min/max и unit')
        physical_unit(spec['unit'])
        names.add(spec['name'])


def metric_snapshot(science, specs):
    """Удерживать только запрошенные скаляры; неизвестные значения остаются null."""
    result = {}
    for spec in specs:
        key = spec['metric']
        value = None if science is None else science['metrics'].get(key)
        result[spec['name']] = (None if value is None else
            convert_value(value, science['metric_units'].get(key), spec['unit'], field=key))
    return result


def compare(reference, realized, specs):
    """Signed loss > 0 означает ухудшение; улучшения не обрезаются до нуля."""
    result = {}
    for spec in specs:
        name = spec['name']
        nominal, actual = reference.get(name), realized.get(name)
        loss = None if nominal is None or actual is None else (
            nominal - actual if spec['direction'] == 'max' else actual - nominal)
        if loss is not None and not math.isfinite(loss):
            raise PlannerError('METRIC_VALUE_INVALID', 'Разность научных метрик должна быть конечной', metric=spec['metric'])
        result[name] = {'reference': nominal, 'realized': actual, 'signed_loss': loss, 'unit': spec['unit']}
    return result


def summarize(rows, specs, *, alpha, probabilities):
    """Условные оценки явно отделены от полной вероятностной смеси для L1.

При неизвестной метрике хотя бы в одной реализации положительного веса
безусловная цель остаётся null. Иначе оптимизатор мог бы предпочесть отказ,
для которого L4 вообще не смог вычислить качество.
"""
    from mission_planner.plugins.twin.uncertainty import weighted_cvar, weighted_quantiles
    details, metrics, units = {}, {}, {}
    for spec in specs:
        name = spec['name']
        usable = [(r['science_degradation'][name]['signed_loss'], r['weight']) for r in rows
                  if r['weight'] > 0 and r['science_degradation'][name]['signed_loss'] is not None]
        missing = [r for r in rows if r['weight'] > 0 and r['science_degradation'][name]['signed_loss'] is None]
        values, weights = [v for v, w in usable], [w for v, w in usable]
        mass = math.fsum(weights)
        mean = math.fsum(v * (w / mass) for v, w in usable) if usable else None
        cvar = weighted_cvar(values, weights, alpha) if usable else None
        details[name] = {**spec, 'available_probability_mass': mass,
            'unavailable_probability_mass': math.fsum(r['weight'] for r in missing),
            'complete': not missing, 'conditional_mean_signed_loss': mean,
            'conditional_cvar_signed_loss': cvar,
            'conditional_loss_quantiles': weighted_quantiles(values, weights, probabilities) if usable else {},
            'conditioning': 'Реализации с конечной метрикой исходного плана и варианта отказа'}
        for reduction, value in [('mean', mean), ('cvar', cvar)]:
            key = f'science_loss.{name}.{reduction}'
            metrics[key] = None if missing else value
            units[key] = spec['unit']
    return details, metrics, units
