"""L3 spacecraft/svlbi: сохранённые ВИРК-М и БРТК, без новой физики.

Проекция раскрывает одну вложенную запись за раз. Геометрические решения
не являются выбранной траекторией привода; статусы не заменяют счётчики байтов.
"""

import math

from mission_planner.app.extensions import PlotView
from mission_planner.errors import PlannerError

FIELDS = {
    'virk_ground_elevation_deg': ('ВИРК-М: высота КА над горизонтом станции', '°', 'ground_elevation_deg'),
    'virk_azimuth_deg': ('ВИРК-М: допустимые геометрические азимуты', '°', None),
    'virk_elevation_deg': ('ВИРК-М: допустимые геометрические углы места', '°', None),
    'virk_minimum_mean_direction_rate_deg_s': ('ВИРК-М: нижняя граница средней скорости направления', '°/с', 'minimum_mean_direction_rate_deg_s'),
    'virk_max_direction_rate_deg_s': ('ВИРК-М: предел скорости направления', '°/с', 'max_direction_rate_deg_s'),
    **{'virk_direction_'+axis: ('ВИРК-М: направление в системе крепления, '+axis, '1', None) for axis in 'xyz'},
}
STATUS_LABELS = {
    'unknown_dynamic_margin': 'Динамика привода не подтверждена',
    'insufficient_samples': 'Недостаточно отсчётов для проверки скорости',
    'necessary_bound_satisfied': 'Необходимая граница скорости соблюдена; непрерывное сопровождение не подтверждено',
    'exceeded': 'Необходимая скорость превышает предел',
}


def description(field):
    """Физические единицы и ограничения интерпретации задаёт сценарий."""
    if field not in FIELDS:
        return None
    label, unit, _ = FIELDS[field]
    rate = field == 'virk_minimum_mean_direction_rate_deg_s'
    note = ('Средняя скорость относится к интервалу между соседними отсчётами и показана в его конце.' if rate else
            'Геометрические решения в отсчёте; приводом ветвь не выбрана, непрерывность между точками не утверждается.')
    return {'field': field, 'label': label, 'unit': unit, 'zero_limit': False, 'time_field': 'time_s',
            'time_note': note, 'status_field': 'direction_rate_status' if rate else 'dynamic_status',
            'status_labels': STATUS_LABELS}


def project_rows(rows, scenario):
    """Итератор сохраняет исходные строки и раскрывает только числовую геометрию."""
    for row in rows:
        yield row
        for view in row.get('downlink_geometry', []):
            identity = {'time_s': row.get('time_s'), 'table': row.get('table', ''),
                        'link_action_id': view.get('action_id'), 'link_index': view.get('link_index'),
                        'dynamic_status': view.get('dynamic_status'), 'direction_rate_status': view.get('direction_rate_status')}
            values = {key: view[source] for key, (_, _, source) in FIELDS.items() if source and source in view}
            direction = view.get('direction_mount')
            if isinstance(direction, (list, tuple)) and len(direction) == 3:
                values.update({'virk_direction_'+axis: value for axis, value in zip('xyz', direction)})
            yield {**identity, **values}
            # Индекс решения локален отсчёту. Не соединять его линией с другим временем.
            for index, solution in enumerate(view.get('mount_solutions_deg', [])):
                if isinstance(solution, (list, tuple)) and len(solution) == 2:
                    yield {**identity, 'mount_solution_index': index,
                           'virk_azimuth_deg': solution[0], 'virk_elevation_deg': solution[1]}


def group_metadata(row, component):
    """Нельзя объединять различные действия, линии или решения крепления."""
    if 'link_action_id' not in row:
        return None
    action, index, solution = row['link_action_id'], row['link_index'], row.get('mount_solution_index')
    label = f'{action} · линия {index + 1}' if type(index) is int else f'{action} · линия не указана'
    if solution is not None:
        label += f' · решение {solution + 1} в отсчёте'
    return (row.get('table', ''), action, index, solution, component), {
        'label': label, 'action_id': action, 'link_index': index, 'solution_index': solution,
        'component': component, 'table': row.get('table', '')}


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def window_records(entity):
    """Полосы ресурсных интервалов и отдельные точки геометрии: без интерполяции."""
    from mission_planner.adapters.web.telemetry import trace_context
    # Берём исходные вложенные поля; числовая проекция не дублирует их.
    rows, _, _, _ = trace_context(entity)
    for row in rows:
        finish, start = row.get('time_s'), row.get('start_s')
        if not _finite(finish):
            continue
        if _finite(start) and start < finish:
            for state in row.get('downlink_states', []):
                for channel in state.get('channels') or [state]:
                    name = str(state.get('action_id', 'действие не указано'))
                    if channel.get('channel_id') is not None:
                        name += ' · БРТК ' + str(channel['channel_id']).upper()
                    yield {'label': name + ' · ресурсная модель', 'start_s': start, 'end_s': finish,
                           'status': channel.get('status', 'unknown'), 'kind': 'interval'}
        for view in row.get('downlink_geometry', []):
            index = view.get('link_index')
            name = str(view.get('action_id', 'действие не указано')) + (f' · линия {index + 1}' if type(index) is int else '')
            for key, label in [('radio_visible', 'радиовидимость'), ('mechanically_visible', 'механический диапазон')]:
                value = view.get(key)
                yield {'label': name + ' · ' + label, 'start_s': finish, 'end_s': finish,
                       'status': 'active' if value is True else 'unavailable' if value is False else 'unknown', 'kind': 'sample'}
            status = {'necessary_bound_satisfied': 'active', 'exceeded': 'unavailable'}.get(view.get('direction_rate_status'), 'unknown')
            yield {'label': name + ' · необходимая скорость', 'start_s': finish, 'end_s': finish,
                   'status': status, 'kind': 'sample'}


def draw_windows(figure, axis, entity, kind, field):
    """Показать все сохранённые интервалы/точки; пустой L3 не заменять планом."""
    from matplotlib.lines import Line2D
    labels = {}
    colors = {'active': '#157a87', 'unavailable': '#a63735', 'degraded': '#b57916', 'unknown': '#667085'}
    # Группировка уменьшает число объектов Matplotlib; массив исходной L3 не копируется.
    groups = {}
    for record in window_records(entity):
        label = record['label']
        index = labels.setdefault(label, len(labels))
        key = (index, record['kind'], record['status'])
        groups.setdefault(key, []).append((record['start_s'], record['end_s']))
    if not groups:
        raise PlannerError('PLOT_EMPTY', 'В выбранном результате нет геометрии ВИРК-М или интервалов БРТК')
    for (index, kind, status), values in groups.items():
        color = colors.get(status, colors['unknown'])
        if kind == 'interval':
            axis.broken_barh([(start, end-start) for start, end in values], (index-.24, .48), facecolors=color)
        else:
            axis.scatter([start for start, _ in values], [index] * len(values), color=color, marker='|', s=45)
    axis.set(yticks=list(labels.values()), yticklabels=list(labels), xlabel='Время от эпохи, с',
             title='БРТК: интервалы ресурсной модели; ВИРК-М: проверенные точки')
    axis.tick_params(axis='y', labelsize=7)
    axis.legend(handles=[Line2D([], [], color=color, marker='|', linestyle='none', label=label)
        for status, label in [('active', 'Условие соблюдено'), ('unavailable', 'Недоступно / нарушение'),
                              ('degraded', 'Частично доступно'), ('unknown', 'Не подтверждено')]
        for color in [colors[status]]], fontsize=7, loc='upper center', bbox_to_anchor=(.5, -.13), ncols=2)


def provide_link_plot(entity, kind):
    """Этот формат принадлежит КА/КРСДБ; неизвестному прибору не назначается."""
    schedule = getattr(entity, 'schedule', entity)
    if kind != 'downlink_windows' or getattr(getattr(schedule, 'scenario', None), 'scenario', None) not in {'spacecraft', 'svlbi'}:
        return None
    return PlotView(draw=draw_windows, subject=lambda item, kind: item.twin if getattr(item, 'twin', None) is not None else item)
