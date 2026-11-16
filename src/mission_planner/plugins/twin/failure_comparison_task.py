"""Просмотр сохранённых ансамблей всех сценариев через общий read-only task.

Spacecraft §33 и svlbi §26 используют ту же проекцию, что и новый прибор.
Представление не читает samples/телеметрию и не запускает модели.
"""

import math
from copy import deepcopy

from mission_planner.domain import EnsembleResult
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value, physical_unit
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


def _integer(value, field, maximum=None):
    if type(value) is not int or value < 0 or maximum is not None and value > maximum:
        raise PlannerError('COMPARISON_DATA_INVALID', 'Неверный счётчик', field=field)
    return value


def _probability(value, field):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise PlannerError('COMPARISON_DATA_INVALID', 'Нужна вероятность в [0,1]', field=field)
    return value


def comparison_view(summary, identity, *, source, offset=0, limit=20, metric=None):
    """Выбирать только страницу групп и одну метрику, без копии всего summary."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise PlannerError('COMPARISON_PAGE_INVALID', 'Нужны offset ≥ 0 и limit от 1 до 100')
    if metric is not None and (not isinstance(metric, str) or not metric):
        raise PlannerError('COMPARISON_PAGE_INVALID', 'Нужно имя метрики сравнения')
    saved = summary.get('failure_comparison')
    base = {'schema': 'failure-comparison-view-1.0', 'source': source, 'schedule_hash': identity,
            'offset': offset, 'limit': limit, 'rows': [], 'metrics': [], 'selected_metric': None}
    if saved is None:
        return base | {'status': 'not_recorded', 'method': None, 'total': 0,
                       'reason': 'В этой версии ансамбля нет сравнительной сводки. Откройте сохранённую конфигурацию оценки; новый расчёт запускается отдельно.'}
    if not isinstance(saved, dict) or saved.get('schema') != 'failure-comparison-1.0':
        raise PlannerError('COMPARISON_DATA_INVALID', 'Неподдержанная схема сравнения')
    if saved.get('schedule_hash') != identity:
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Сравнение относится к другой версии расписания')
    method = saved.get('method')
    if method not in ('stratified_monte_carlo', 'finite_weighted_event_scenarios'):
        raise PlannerError('COMPARISON_DATA_INVALID', 'Неизвестный метод ансамбля')
    definitions = saved.get('metrics')
    if not isinstance(definitions, list):
        raise PlannerError('COMPARISON_DATA_INVALID', 'Нет определений научного сравнения')
    names = set()
    for definition in definitions:
        if (not isinstance(definition, dict) or set(definition) != {'name','metric','direction','unit'}
                or any(not isinstance(definition[key], str) or not definition[key] for key in ('name','metric'))
                or definition['name'] in names or definition['direction'] not in ('min','max')):
            raise PlannerError('COMPARISON_DATA_INVALID', 'Неверное определение метрики')
        physical_unit(definition['unit'])
        names.add(definition['name'])
    selected = next((item for item in definitions if item['name'] == metric), None) if metric else next(iter(definitions), None)
    if metric and selected is None:
        raise PlannerError('COMPARISON_PAGE_INVALID', 'Нет такой метрики в сохранённом сравнении', metric=metric)
    groups = saved.get('groups')
    if not isinstance(groups, list):
        raise PlannerError('COMPARISON_DATA_INVALID', 'Нет сценариев сравнения')
    rows = []
    for group in groups[offset:offset+limit]:
        if not isinstance(group, dict) or not isinstance(group.get('name'), str) or not group['name']:
            raise PlannerError('COMPARISON_DATA_INVALID', 'Нужно имя сценария')
        count = _integer(group.get('samples'), 'samples')
        states = group.get('status_counts', {})
        state_names = ('success', 'execution_success', 'observation_success') if method == 'stratified_monte_carlo' else ('repair_success','execution_success','observation_success')
        checked_states = {}
        for field in state_names:
            values = states.get(field, {})
            known = _integer(values.get('known'), field+'.known', count)
            successes = _integer(values.get('successes'), field+'.successes', known)
            checked_states[field] = {'known': known, 'successes': successes}
        interval = group.get('conditional_success_interval')
        if interval is not None:
            if not isinstance(interval, list) or len(interval) != 2:
                raise PlannerError('COMPARISON_DATA_INVALID', 'Неверный доверительный интервал')
            interval = [_probability(value, 'conditional_success_interval') for value in interval]
            if interval[0] > interval[1]:
                raise PlannerError('COMPARISON_DATA_INVALID', 'Границы интервала переставлены')
        failure_counts = group.get('failure_counts', {})
        if not isinstance(failure_counts, dict) or any(not isinstance(code, str) for code in failure_counts):
            raise PlannerError('COMPARISON_DATA_INVALID', 'Неверный набор причин отказа')
        failures = {code: _integer(value, code, count) for code,value in failure_counts.items()}
        science = None
        if selected:
            raw = group.get('science', {}).get(selected['name'])
            if not isinstance(raw, dict) or raw.get('samples') != count:
                raise PlannerError('COMPARISON_DATA_INVALID', 'Неверный знаменатель научного сравнения')
            pairs = _integer(raw.get('paired_samples'), 'paired_samples', count)
            science = {'paired_samples': pairs, 'samples': count}
            for key in ('reference_mean','realized_mean','signed_loss_mean'):
                value = raw.get(key)
                if value is not None and (not count or pairs != count):
                    raise PlannerError('COMPARISON_DATA_INVALID', 'Неполная выборка не имеет безусловного среднего')
                science[key] = None if value is None else convert_value(value, selected['unit'], selected['unit'], field=key)
        rows.append({'name': group['name'], 'probability': _probability(group.get('probability'), 'probability'),
                     'samples': count, 'status_counts': checked_states, 'conditional_success_interval': interval,
                     'failure_counts': failures, 'science': science})
    confidence = summary.get('confidence') if method == 'stratified_monte_carlo' else None
    if confidence is not None: confidence = _probability(confidence, 'confidence')
    return base | {'status': 'recorded', 'method': method, 'confidence': confidence, 'total': len(groups), 'rows': rows,
                   'metrics': deepcopy(definitions), 'selected_metric': deepcopy(selected)}


class FailureComparison(ScenarioTask):
    """Сравнить готовые сценарии отказов; входы независимы от типа прибора."""

    TASK = 'failure_comparison'
    PARAMETERS_SCHEMA = object_schema({
        **{key: {'type': ['integer', 'string']} for key in ('offset', 'limit')},
        'metric': {'type': ['string', 'null']}, 'ensemble_name': {'type': 'string', 'minLength': 1}},
        error_code='COMPARISON_PAGE_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True

    def _arguments(self, attributes):
        if set(attributes) - {'offset','limit','metric','ensemble_name'}:
            raise PlannerError('COMPARISON_PAGE_INVALID', 'Допустимы offset, limit, metric и ensemble_name')
        values = {key: value for key,value in attributes.items() if key != 'ensemble_name'}
        try:
            for key in ('offset','limit'):
                if key in values and isinstance(values[key], str): values[key] = int(values[key])
        except ValueError as error:
            raise PlannerError('COMPARISON_PAGE_INVALID', 'Параметры страницы должны быть целыми') from error
        return values

    def run_ensembleresult(self, obj, attributes):
        if 'ensemble_name' in attributes:
            raise PlannerError('COMPARISON_PAGE_INVALID', 'Ансамбль уже выбран')
        return comparison_view(obj.summary, obj.schedule_hash, source=obj.name, **self._arguments(attributes))

    def run_planevaluation(self, obj, attributes):
        values = self._arguments(attributes)
        identity = schedule_hash(obj.schedule)
        if 'ensemble_name' in attributes:
            name = attributes['ensemble_name']
            if not isinstance(name, str) or not name:
                raise PlannerError('COMPARISON_PAGE_INVALID', 'Нужно имя ансамбля')
            ensemble = self.planner.project.get_item(name)
            if not isinstance(ensemble, EnsembleResult) or ensemble.schedule_hash != identity:
                raise PlannerError('REPORT_SOURCE_MISMATCH', 'Выберите ансамбль той же версии расписания')
            return comparison_view(ensemble.summary, identity, source=ensemble.name, **values)
        return comparison_view(obj.robustness, identity, source=obj.name, **values)
