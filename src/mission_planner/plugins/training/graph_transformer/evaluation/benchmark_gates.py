"""Training §§38,49,50: полный контракт критериев допуска L1/L2.

Имена gates не выбираются из входного JSON. Численные gates сверяются с
сохранёнными интервалами и заранее заданными порогами; прочие критерии содержат
результаты штатных проверок benchmark. Это проверка evidence, не повтор L3/L4.
"""

import json
import math

from mission_planner.errors import PlannerError

BASE = {'enough_test_families', 'no_observed_hidden_physical_failure', 'failure_noninferiority',
        'cost_improvement', 'uses_learned_planning', 'ranking_useful', 'ood_fallback'}
OUTER = {'complete_pair_timing', 'all_classical_fronts_covered', 'all_retained_plans_physically_checked'}
DIAGNOSTICS = {'measured_model_diagnostics', 'complete_gds_diagnostics'}
L2 = {'structural_feasibility'}
PREVIOUS = {'enough_test_families', 'no_observed_hidden_physical_failure', 'failure_noninferiority'}


def _invalid(message):
    """Неполный отчёт не может давать validated/production даже при passed=true."""
    raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', message)


def _number(value, name, *, lower=None, upper=None):
    """Конечные числовые пороги/границы; boolean не является наблюдением."""
    if (type(value) not in (int, float) or not math.isfinite(value)
            or (lower is not None and value < lower) or (upper is not None and value > upper)):
        _invalid('Некорректное числовое поле benchmark: ' + name)
    return value


def _count(value, name, minimum=0):
    """Счётчик отражает целое число наблюдений, а не округлённую оценку."""
    if type(value) is not int or value < minimum:
        _invalid('Некорректный счётчик benchmark: ' + name)
    return value


def minimum_feasibility(configuration):
    """§49.3: явная минимальная доля допустимых L2 планов, без скрытого порога."""
    value = configuration.get('minimum_structural_feasible_fraction')
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 1:
        raise PlannerError('BENCHMARK_CONFIG_INVALID', 'Задайте minimum_structural_feasible_fraction в (0,1]')
    return value


def _interval(metrics, name):
    """Отсутствие интервала допустимо в неуспешном benchmark, но не означает ноль."""
    item = metrics['intervals'][name]
    count = _count(item['families'], name + '.families')
    interval = item['interval']
    if interval is not None:
        if not isinstance(interval, list) or len(interval) != 2:
            _invalid('Интервал должен содержать нижнюю и верхнюю границы')
        lower, upper = [_number(value, name) for value in interval]
        if lower > upper or count == 0:
            _invalid('Границы интервала или число families противоречат друг другу')
    return count, interval


def _check(metrics, configuration, tolerances, *, role, previous=False):
    """Пересчитать пороговые решения и требовать все штатные критерии роли."""
    expected = (PREVIOUS if previous else BASE | DIAGNOSTICS) | {'objective:' + name for name in tolerances}
    if role == 'l1':
        expected |= OUTER - ({'complete_pair_timing'} if previous else set())
    elif not previous:
        expected |= L2
    selected_previous = configuration.get('previous_production', {}).get('status') == 'selected'
    if selected_previous and not previous:
        expected |= {'previous_production_noninferiority'}
    gates = metrics.get('gates')
    if (not isinstance(gates, dict) or set(gates) != expected or any(type(value) is not bool for value in gates.values())
            or type(metrics.get('passed')) is not bool or metrics['passed'] != all(gates.values())):
        _invalid('Нужен полный согласованный набор логических критериев допуска ' + role)
    minimum = _count(configuration['minimum_test_families'], 'minimum_test_families', 2)
    maximum_failure = _number(configuration['maximum_failure_increase'], 'maximum_failure_increase', lower=0, upper=1)
    count, failure = _interval(metrics, 'new_failure_probability')
    sample_count = count if previous else _count(metrics['test_families'], 'test_families')
    if count != sample_count:
        _invalid('Интервал отказов относится к другому числу test families')
    computed = {'enough_test_families': sample_count >= minimum,
                'failure_noninferiority': count >= minimum and failure is not None and
                    failure[1] <= maximum_failure}
    if failure is not None and not 0 <= failure[0] <= failure[1] <= 1:
        _invalid('Интервал вероятности нового отказа выходит за [0,1]')
    thresholds = {name: -_number(tolerance, 'objective_absolute_tolerance', lower=0) for name, tolerance in tolerances.items()}
    if not previous:
        test = _count(metrics['test_instances'], 'test_instances')
        ood = _count(metrics['ood_instances'], 'ood_instances')
        if test < sample_count or (gates['ood_fallback'] and not ood):
            _invalid('Успешный критерий не имеет соответствующих test/OOD наблюдений')
        ranking_pairs = _count(metrics['ranking_pairs'], 'ranking_pairs')
        if role == 'l2':
            threshold = _number(configuration['minimum_structural_feasible_fraction'],
                                'minimum_structural_feasible_fraction', lower=0, upper=1)
            if threshold == 0:
                _invalid('Минимальная доля допустимых L2 планов должна быть положительной')
            outcomes = metrics['algorithms']['learned']
            attempts = _count(outcomes['instances'], 'learned.instances')
            feasible = _count(outcomes['structural_feasible_count'], 'learned.structural_feasible_count')
            fraction = outcomes['structural_feasible_fraction']
            if attempts:
                _number(fraction, 'learned.structural_feasible_fraction', lower=0, upper=1)
            if attempts != test or feasible > attempts or fraction != (feasible / attempts if attempts else None):
                _invalid('Число допустимых планов, доля и test population не согласованы')
            computed['structural_feasibility'] = attempts > 0 and fraction >= threshold
        cost = _number(configuration['minimum_cost_reduction'], 'minimum_cost_reduction', lower=0, upper=1)
        ranking = _number(configuration['minimum_ranking_gain'], 'minimum_ranking_gain', lower=0, upper=.5)
        if cost == 1 or not 0 < ranking < .5:
            _invalid('Пороги cost/ranking вне поддерживаемого диапазона')
        thresholds.update(relative_cost_reduction=cost, ranking_accuracy=.5 + ranking)
        if type(metrics['model_diagnostics']['measured_test_family_coverage']) is not bool:
            _invalid('Результат measured diagnostics должен быть boolean')
        computed['measured_model_diagnostics'] = metrics['model_diagnostics']['measured_test_family_coverage']
    for name, threshold in thresholds.items():
        count, interval = _interval(metrics, name)
        population = ranking_pairs if name == 'ranking_accuracy' and not previous else sample_count
        if count > population:
            _invalid('Число наблюдаемых families превышает test population')
        key = {'relative_cost_reduction': 'cost_improvement', 'ranking_accuracy': 'ranking_useful'}.get(name, 'objective:' + name)
        computed[key] = count >= minimum and interval is not None and interval[0] >= threshold
        if key == 'cost_improvement' and computed[key]:
            computed[key] = interval[0] > 0
    if any(gates[key] != value for key, value in computed.items()):
        _invalid('Критерии допуска противоречат сохранённым интервалам/порогам')


def validate_gate_evidence(evidence):
    """Один контракт для producer, promotion, runtime и рекомендации отчёта."""
    try:
        configuration, metrics, definitions = (evidence[key] for key in ('configuration', 'metrics', 'objective_definitions'))
        if not all(isinstance(value, dict) for value in (configuration, metrics, definitions)):
            _invalid('Configuration, metrics и objective_definitions должны быть объектами')
        for _ in json.JSONEncoder(allow_nan=False).iterencode([configuration, metrics, definitions]):
            pass
        role = configuration.get('role', 'l2')
        if role not in ('l1', 'l2') or not isinstance(definitions, dict) or not definitions:
            _invalid('Нужны роль benchmark и определения всех objectives')
        if set(definitions) & {'failure_increase', 'relative_cost_reduction', 'new_failure_probability',
                               'ranking_accuracy', 'benchmark:hypervolume'}:
            _invalid('Имя objective совпадает со служебной статистикой benchmark')
        confidence = _number(configuration['confidence'], 'confidence', lower=0, upper=1)
        if not 0 < confidence < 1:
            _invalid('Confidence должно лежать в (0,1)')
        tolerances = dict(configuration['objective_absolute_tolerance'])
        if set(tolerances) != set(definitions):
            _invalid('Допуски должны соответствовать каждому objective')
        if role == 'l1':
            tolerances['benchmark:hypervolume'] = configuration['hypervolume']['absolute_tolerance']
        _check(metrics, configuration, tolerances, role=role)
        previous_status = configuration.get('previous_production', {}).get('status')
        if previous_status not in ('selected', 'not_available'):
            _invalid('Нужно явное наличие или отсутствие предыдущей production модели')
        selected = previous_status == 'selected'
        previous = metrics.get('previous_production', {})
        if selected:
            if previous.get('status') != 'evaluated':
                _invalid('Предыдущая production модель не была оценена')
            _check(previous, configuration, tolerances, role=role, previous=True)
            if metrics['gates']['previous_production_noninferiority'] != previous['passed']:
                _invalid('Итог не соответствует проверке предыдущей модели')
        elif previous.get('status') != 'not_available':
            _invalid('Статус сравнения с предыдущей моделью не соответствует конфигурации')
    except PlannerError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
        raise PlannerError('BENCHMARK_EVIDENCE_MISMATCH', 'Неполный контракт критериев benchmark') from error
    return evidence
