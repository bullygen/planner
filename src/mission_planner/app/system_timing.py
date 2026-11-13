"""Выбранное время общей программы → обычные окна целей каждого исполнителя."""
import math

from mission_planner.domain import TimeWindow
from mission_planner.errors import PlannerError


def request_window(request):
    """Окно остаётся исходным, пока пользователь не выбрал точное начало."""
    if 'start_s' in request:
        return [request['start_s'], request['start_s'] + request['duration_s']]
    return list(request['window_s'])


def apply_program_timing(intent, system, mapping):
    """Сузить нативное окно без изменения исходного допустимого окна в составе.

    Одна календарная запись должна соответствовать одному действию. Проверка
    физики, пересечений и общих правил остаётся у штатных L2/L3.
    """
    quantum = intent.scenario.time_quantum_s
    for request in [*system['observations'], *system['transfers']]:
        if 'start_s' not in request:
            continue
        names = mapping[request['id']]
        if len(names) != 1:
            raise PlannerError('SYSTEM_TIME_PROJECTION',
                'Выбранному началу требуется одно нативное действие', request_id=request['id'])
        goal = intent.goals.get(names[0])
        if goal.duration_s != request['duration_s']:
            raise PlannerError('SYSTEM_TIME_PROJECTION',
                'Нативная длительность должна совпадать с общей программой', request_id=request['id'])
        if any(not math.isclose(value / quantum, round(value / quantum), rel_tol=0., abs_tol=1e-8)
               for value in (request['start_s'], request['duration_s'])):
            raise PlannerError('SYSTEM_TIME_GRID',
                'Начало и длительность должны лежать на временной сетке модели',
                request_id=request['id'], quantum_s=quantum)
        begin, end = request_window(request)
        if not any(window.start_s <= begin < end <= window.end_s for window in goal.windows):
            raise PlannerError('SYSTEM_TIME_NATIVE_WINDOW',
                'Выбранное время выходит за окно, подготовленное моделью', request_id=request['id'])
        goal.windows = [TimeWindow(name='requested-time', start_s=begin, end_s=end)]
