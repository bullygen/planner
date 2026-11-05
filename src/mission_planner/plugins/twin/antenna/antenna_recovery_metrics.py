"""L1/L4 antennaarray: сравнение реального результата recovery с nominal.

Используется существующий Fisher с nuisance/prior, а не сумма произвольных
показателей. Отношение determinants вычисляется из разности logdet при одной
системе нормировки. Неизвестное качество не заменяется нулём.
"""

from collections import defaultdict
from copy import deepcopy
import math

from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value
from mission_planner.storage.local_project_store import digest

EOP_FIELDS = {'fisher_logdet_scaled': '1', 'sigma_xp_rad': 'rad', 'sigma_yp_rad': 'rad', 'sigma_ut1_s': 's'}


def science_summary(execution, data, science, requirements, *, at_s=None):
    """Сохранить скаляры успешных сканов и область модели, без плотных L4 массивов."""
    fields = {r['metric']: r['unit'] for r in requirements} | EOP_FIELDS
    metrics, units = {}, {}
    for field, unit in fields.items():
        value = science.metrics.get(field)
        metrics[field] = None if value is None else convert_value(value, science.metric_units.get(field), unit, field=field)
        units[field] = unit
    # Устанавливаемый L4 контракт: один record — успешная baseline delay.
    observed = {r['scan_id'] for r in data.records}
    actions = {a.name: a for a in execution.executed_actions if a.kind == 'science_scan'}
    if not observed <= actions.keys():
        raise PlannerError('RECOVERY_SCIENCE_INVALID', 'L4 ссылается на неисполненный scan')
    intervals = sorted((actions[key].start_s, actions[key].get_end_s()) for key in observed)
    gap, previous = 0., 0.
    for begin, end in intervals:
        gap = max(gap, begin-previous)
        previous = max(previous, end)
    gap = max(gap, execution.schedule.scenario.horizon_s-previous)
    passed = None if not requirements or any(metrics[r['metric']] is None for r in requirements) else all(
        (convert_value(metrics[r['metric']], units[r['metric']], r['unit'], field=r['metric']) >= r['threshold']
         if r['relation'] == 'min' else convert_value(metrics[r['metric']], units[r['metric']], r['unit'], field=r['metric']) <= r['threshold'])
        for r in requirements)
    scales = data.arrays.get('parameter_scales', [])[:3]
    return {'metrics': metrics, 'metric_units': units, 'identifiable': science.metrics.get('identifiable'),
            'successful_scans': len(observed), 'successful_baseline_delays': len(data.records),
            'time_to_first_science_s': min((end-at_s for begin, end in intervals if begin >= at_s), default=None) if at_s is not None else None,
            'max_observation_gap_s': gap, 'quality_pass': passed,
            'eop_names': science.inference.get('parameter_names', [])[:3],
            'scale_hash': digest(scales) if len(scales) == 3 and all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in scales) else None,
            'fidelity': science.fidelity, 'model_scope': deepcopy(science.provenance.get('model_scope')),
            'applicability': list(science.applicability)}


def science_comparison(nominal, actual, at_s):
    """R=exp(logdet(F_actual)-logdet(F_nominal)); ratio логарифмов не используется."""
    result = {'science_retention': None, 'retention_status': 'unknown', 'sigma_ratios': {},
              'scan_retention': actual['successful_scans']/nominal['successful_scans'] if nominal['successful_scans'] else None,
              'baseline_retention': actual['successful_baseline_delays']/nominal['successful_baseline_delays'] if nominal['successful_baseline_delays'] else None,
              'time_to_first_science_s': actual['time_to_first_science_s']}
    reference = nominal['metrics'].get('fisher_logdet_scaled')
    measured = actual['metrics'].get('fisher_logdet_scaled')
    if reference is not None and nominal['identifiable'] is True:
        if actual['identifiable'] is False:
            result['retention_status'] = 'unidentifiable'
        elif measured is not None and actual['identifiable'] is True:
            if (nominal['eop_names'] != actual['eop_names'] or len(nominal['eop_names']) != 3
                    or nominal['scale_hash'] is None or nominal['scale_hash'] != actual['scale_hash']):
                raise PlannerError('RECOVERY_INFORMATION_BASIS', 'Для отношения Fisher нужны одни EOP и одна нормировка')
            try:
                result['science_retention'] = math.exp(measured-reference)
                result['retention_status'] = 'computed'
            except OverflowError:
                result['retention_status'] = 'numeric_overflow'
    for field in EOP_FIELDS.keys() - {'fisher_logdet_scaled'}:
        before, after = nominal['metrics'].get(field), actual['metrics'].get(field)
        result['sigma_ratios'][field] = after/before if before is not None and before > 0 and after is not None else None
    return result


def changed_goal_count(original, repaired, at_s):
    """Число будущих целей с изменённым назначением; ID/порядок списка не метрика."""
    def signatures(schedule):
        groups = defaultdict(list)
        for action in schedule.actions:
            if action.kind == 'science_scan' and action.get_end_s() > at_s:
                groups[action.goal_id].append((action.start_s, action.duration_s, action.target_id, tuple(sorted(action.resources))))
        return {key: sorted(values) for key, values in groups.items()}
    before, after = signatures(original), signatures(repaired)
    return sum(before.get(key) != after.get(key) for key in before.keys() | after.keys())
