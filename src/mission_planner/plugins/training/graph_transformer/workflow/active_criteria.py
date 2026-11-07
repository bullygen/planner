"""Training §30: размерные пороги границ и прирост dominated hypervolume.

Формулы физических метрик принадлежат L3/L4. Здесь используются только
объявленные обученные heads с единицами; прогноз не подтверждает допустимость.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.units import metric_converter


def finite(value, *, minimum=None, positive=False):
    """Конечный JSON scalar без boolean, переполнений и скрытого округления."""
    try:
        return (type(value) in (int, float) and math.isfinite(value)
                and (minimum is None or value >= minimum) and (not positive or value > 0))
    except OverflowError:
        return False


def invalid(message):
    raise PlannerError('AGGREGATION_CONFIG_INVALID', message)


def physical_head(head, sources, unit, *, allow_fast=False):
    """Общий обученный источник и совместимая единица; fast допустим только для HVI."""
    source = sources.get(head)
    if not source or source.get('tier') not in (('fast', 'expensive') if allow_fast else ('expensive',)):
        invalid('Критерий требует общую обученную физическую/science head с явным источником')
    try:
        metric_converter(source.get('unit'), unit, field=head)
    except (PlannerError, TypeError) as error:
        raise PlannerError('AGGREGATION_CONFIG_INVALID', 'Несовместимые единицы критерия', head=head) from error
    return source


def validate_criteria(config, sources):
    """Проверить все выбранные критерии до загрузки моделей и чтения истории."""
    priorities = config['selection_priority']
    boundaries = config.get('physical_boundary')
    if boundaries is not None or 'physical_boundary' in priorities:
        if not isinstance(boundaries, dict) or not boundaries:
            invalid('physical_boundary требует непустой словарь heads')
        for head, rule in boundaries.items():
            if (not isinstance(rule, dict) or set(rule) != {'bound', 'side', 'distance', 'unit'}
                    or rule['side'] not in ('lower', 'upper') or not finite(rule['bound'])
                    or not finite(rule['distance'], minimum=0)):
                invalid('Граница требует side=lower/upper, bound, неотрицательную distance и unit')
            physical_head(head, sources, rule['unit'])
    improvement = config.get('pareto_improvement')
    if improvement is not None or 'pareto_improvement' in priorities:
        fields = {'objectives', 'scales', 'reference_point', 'units', 'minimum_improvement', 'max_archive_points'}
        if not isinstance(improvement, dict) or set(improvement) != fields:
            invalid('Для HVI нужны objectives/scales/reference_point/units, minimum_improvement и max_archive_points')
        heads = improvement['objectives']
        if (not isinstance(heads, list) or not heads or any(not isinstance(head, str) for head in heads)
                or len(heads) != len(set(heads)) or not finite(improvement['minimum_improvement'], minimum=0)
                or type(improvement['max_archive_points']) is not int or improvement['max_archive_points'] < 1):
            invalid('Неверные objectives или бюджет HVI')
        for key in ('scales', 'reference_point', 'units'):
            if not isinstance(improvement[key], dict) or set(improvement[key]) != set(heads):
                invalid('Координаты HVI должны точно соответствовать objectives')
        for head in heads:
            if not finite(improvement['scales'][head], positive=True) or not finite(improvement['reference_point'][head]):
                invalid('HVI требует конечную reference point и положительные scales')
            origin = physical_head(head, sources, improvement['units'][head], allow_fast=True)
            if not head.startswith('objective:') or origin.get('definition', {}).get('direction') not in ('min', 'max'):
                invalid('HVI требует объявленные objectives с направлением min/max')
    errors = config.get('prediction_error')
    if errors is not None or 'prediction_error' in priorities:
        if (not isinstance(errors, dict) or set(errors) != {'thresholds', 'scope'}
                or errors['scope'] not in ('instance', 'family')
                or not isinstance(errors['thresholds'], dict) or not errors['thresholds']):
            invalid('prediction_error требует thresholds и scope=instance/family')
        for head, rule in errors['thresholds'].items():
            if not isinstance(rule, dict) or set(rule) != {'absolute', 'unit'} or not finite(rule['absolute'], minimum=0):
                invalid('Порог прошлой ошибки требует absolute ≥ 0 и unit')
            physical_head(head, sources, rule['unit'])
    evidence = config.get('evidence')
    if evidence is not None or improvement is not None or errors is not None:
        if (not isinstance(evidence, dict) or set(evidence) != {'datasets', 'max_episodes', 'max_instances'}
                or not isinstance(evidence['datasets'], list) or not evidence['datasets']
                or any(not isinstance(name, str) or not name for name in evidence['datasets'])
                or len(evidence['datasets']) != len(set(evidence['datasets']))
                or any(type(evidence[key]) is not int or evidence[key] < 1 for key in ('max_episodes', 'max_instances'))):
            invalid('evidence требует разные DatasetManifest names и положительные max_episodes/max_instances')


def prediction_value(prediction, head):
    """Отсутствие прогноза отмечается вызывающим; повреждённый прогноз — ошибка."""
    metrics = prediction.get('metrics') if isinstance(prediction, dict) else None
    value = metrics.get(head) if isinstance(metrics, dict) else None
    if not finite(value):
        raise PlannerError('MODEL_PREDICTION_INVALID', 'Нужен конечный прогноз объявленной головы', head=head)
    return value


def boundary_result(predictions, configuration, sources):
    """Полоса по обе стороны заданной границы; расстояния разных единиц не суммируются."""
    report = {'available': any(value is not None for value in predictions), 'heads': {}, 'selected': False}
    for head, rule in configuration.items():
        convert = metric_converter(sources[head]['unit'], rule['unit'], field=head)
        margins = [None if prediction is None else
                   (convert(prediction_value(prediction, head)) - rule['bound']) * (1 if rule['side'] == 'lower' else -1)
                   for prediction in predictions]
        if any(value is not None and not math.isfinite(value) for value in margins):
            raise PlannerError('MODEL_PREDICTION_INVALID', 'Переполнение запаса до границы', head=head)
        selected = any(value is not None and abs(value) <= rule['distance'] for value in margins)
        report['heads'][head] = {'predicted_signed_margins': margins, **rule, 'selected': selected}
        report['selected'] |= selected
    return report


class HypervolumeImprovement:
    """pymoo HV(P∪{ŷ})−HV(P); среднее K прогнозов, без заявления posterior EHVI."""

    def __init__(self, points, configuration, sources):
        import numpy as np
        from pymoo.indicators.hv import HV
        self.np, self.config, self.sources = np, configuration, sources
        self.heads = configuration['objectives']
        self.directions = [1. if sources[head]['definition']['direction'] == 'min' else -1. for head in self.heads]
        self.convert = [metric_converter(sources[head]['unit'], configuration['units'][head], field=head) for head in self.heads]
        self.scales = np.array([configuration['scales'][head] for head in self.heads], dtype=float)
        self.reference = np.array([configuration['reference_point'][head] for head in self.heads], dtype=float)
        self.front = np.array([self.transform(point) for point in points], dtype=float).reshape((-1, len(self.heads)))
        self.indicator = HV(ref_point=np.zeros(len(self.heads)))
        self.base = float(self.indicator.do(self.front)) if len(self.front) else None
        if self.base is not None and not math.isfinite(self.base):
            raise PlannerError('MODEL_PREDICTION_INVALID', 'Неконечный объём измеренного Pareto archive')

    def transform(self, values):
        """Фиксированные единицы/масштабы и направления; reference становится нулём."""
        value = self.np.array([convert(values[head]) for head, convert in zip(self.heads, self.convert)])
        with self.np.errstate(over='ignore', invalid='ignore', divide='ignore'):
            result = (value - self.reference) * self.directions / self.scales
        if not self.np.isfinite(result).all():
            raise PlannerError('MODEL_PREDICTION_INVALID', 'Неконечные нормированные координаты HVI')
        return result

    def evaluate(self, predictions):
        """Нет архива или любого из K прогнозов — unavailable, а не нулевой HVI."""
        report = {'available': self.base is not None and all(value is not None for value in predictions),
                  'archive_points': len(self.front), 'baseline_hypervolume': self.base,
                  'per_model_hvi': None, 'mean_hvi': None, 'selected': False}
        if not report['available']:
            return report
        scores = []
        for prediction in predictions:
            candidate = self.transform({head: prediction_value(prediction, head) for head in self.heads})
            combined = self.np.vstack((self.front, candidate))
            score = float(self.indicator.do(combined)) - self.base
            if not math.isfinite(score):
                raise PlannerError('MODEL_PREDICTION_INVALID', 'Неконечный прогноз HVI')
            scores.append(score)
        mean = math.fsum(value / len(scores) for value in scores)
        report.update(per_model_hvi=scores, mean_hvi=mean, selected=mean > self.config['minimum_improvement'])
        return report
