"""Training §30: явные критерии отбора, без предметной физики и научных labels."""

import math
from copy import deepcopy

from mission_planner.errors import PlannerError


def comparable_heads(entries):
    """Сравнивать только обученные величины с одинаковым полным паспортом источника.

    Нормировки разных checkpoints могут отличаться: inference уже вернул исходные
    единицы. Единицы, определения, producer и fidelity автоматически не сближаются.
    """
    common = set.intersection(*(set(entry.contract['regression_heads']) for entry in entries))
    sources, excluded = {}, {}
    for head in sorted(common):
        labels = [entry.contract.get('head_label_sources', {}).get(head, {}) for entry in entries]
        if any(label.get('trained') is not True or not isinstance(label.get('label_source'), dict) for label in labels):
            excluded[head] = 'untrained_or_missing_source'
        elif any(label['label_source'] != labels[0]['label_source'] for label in labels[1:]):
            excluded[head] = 'different_label_source'
        else:
            sources[head] = deepcopy(labels[0]['label_source'])
    return sources, excluded


def selection_configuration(configuration, entries):
    """Проверить бюджет и сравнимость до загрузки весов, учителя и публикации."""
    if not isinstance(configuration, dict):
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Нужен объект конфигурации отбора')
    config = deepcopy(configuration)
    limits = {'max_ensemble_parameters': (1, None), 'max_instances': (1, 1000000),
              'max_proposals_per_model': (1, 256), 'max_rollouts': (0, None), 'seed': (0, None)}
    for field, (lower, upper) in limits.items():
        value = config.get(field)
        if type(value) is not int or value < lower or (upper is not None and value > upper):
            raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Нужен целый бюджет/seed в допустимом диапазоне', field=field)
    if not isinstance(config.get('search'), dict):
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'search должен быть объектом')
    priorities = config.get('selection_priority')
    allowed = {'ood', 'disagreement', 'model_disagreement', 'high_uncertainty', 'window_boundary',
               'physical_boundary', 'pareto_improvement', 'prediction_error'}
    if (not isinstance(priorities, list) or not priorities
            or any(not isinstance(name, str) or name not in allowed for name in priorities)
            or len(priorities) != len(set(priorities))):
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Неверный список критериев отбора')
    if sum(entry.contract['parameter_count'] for entry in entries) > config['max_ensemble_parameters']:
        raise PlannerError('INFERENCE_BUDGET', 'Ensemble превышает бюджет параметров')
    sources, excluded = comparable_heads(entries)
    thresholds = config.get('variance_thresholds', {})
    if (not isinstance(thresholds, dict) or any(head not in sources for head in thresholds)
            or any(type(value) not in (int, float) or value < 0 or not math.isfinite(value) for value in thresholds.values())):
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Variance thresholds требуют сравнимые обученные heads и конечные неотрицательные числа')
    if 'high_uncertainty' in priorities and (len(entries) < 2 or not thresholds):
        raise PlannerError('ENSEMBLE_REQUIRED', 'Ensemble variance требует минимум две модели и явные thresholds')
    if 'model_disagreement' in priorities and len(entries) < 2:
        raise PlannerError('ENSEMBLE_REQUIRED', 'Межмодельное расхождение требует минимум две модели')
    boundary = config.get('window_boundary_s')
    if ('window_boundary_s' in config or 'window_boundary' in priorities) and (
            type(boundary) not in (int, float) or boundary < 0 or not math.isfinite(boundary)):
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Задайте конечный window_boundary_s ≥ 0')
    from mission_planner.plugins.training.graph_transformer.workflow.active_criteria import validate_criteria
    validate_criteria(config, sources)
    return config, sources, excluded
