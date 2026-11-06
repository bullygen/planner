"""Проверка общих результатов поиска без знания алгоритма или физического прибора."""
import json
import math

from mission_planner.domain.objectives import objective_units
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value


def validate_optimization_result(result, scenario, mode):
    """Проверить JSON, счётчики, фронт и единицы; не доказывать глобальный оптимум.

    Значения должны уже иметь единицы критериев исходной задачи. Эта проверка
    не заменяет физический evaluator и происхождение отдельных оценок.
    """
    units = objective_units(scenario)

    def fail(message):
        raise PlannerError('OPTIMIZER_RESULT_INVALID', message)

    def measurements(row):
        if not isinstance(row, dict) or row.get('objective_units') != units:
            fail('Результат должен объявлять единицы всех критериев исходной задачи')
        values = row.get('objectives')
        if not isinstance(values, dict) or set(values) != set(units):
            fail('Нужны значения всех критериев без дополнительных или пропущенных имён')
        for name, unit in units.items():
            if type(values[name]) not in (int, float) or not math.isfinite(values[name]):
                fail('Критерий должен быть конечным числом, без None или логических значений')
            try:
                convert_value(values[name], unit, unit, field=name)
            except PlannerError as error:
                raise PlannerError('OPTIMIZER_RESULT_INVALID', 'Некорректное значение критерия', objective=name) from error

    def front(summary):
        if not isinstance(summary, dict) or summary.get('objective_units') != units:
            fail('Сводка должна объявлять единицы исходных критериев')
        points = summary.get('front')
        evaluated, feasible = summary.get('evaluation_count'), summary.get('feasible_count')
        if (not isinstance(points, list) or type(evaluated) is not int or type(feasible) is not int
                or not evaluated >= feasible >= len(points) >= 0):
            fail('Нужны согласованные неотрицательные счётчики и список front')
        for point in points:
            measurements(point)
            if not isinstance(point.get('schedule'), str) or not point['schedule'].strip():
                fail('Точка фронта должна ссылаться на своё расписание')

    if not isinstance(result, dict):
        fail('Вычислитель должен вернуть словарь результата')
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(result):
            pass
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('OPTIMIZER_RESULT_INVALID', 'Результат должен содержать конечные JSON-данные') from error
    if mode == 'pareto':
        front(result)
    elif mode == 'extrema':
        if not set(units) <= set(result):
            fail('Для extrema нужны отдельные результаты всех критериев')
        for name in units:
            front(result[name])
    elif mode == 'sensitivity':
        if (result.get('objective_units') != units or not isinstance(result.get('records'), list)
                or not isinstance(result.get('regressions'), dict)
                or set(result['regressions']) - set(units)):
            fail('Нужны записи конфигураций, анализ и единицы sensitivity')
        for row in result['records']:
            if not isinstance(row, dict) or type(row.get('feasible')) is not bool:
                fail('Каждая конфигурация должна иметь явный признак допустимости')
            if row['feasible']:
                measurements(row)
    else:
        fail('Неизвестный режим результата')
    return result
