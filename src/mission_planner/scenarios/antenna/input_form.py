"""Форма собственной антенной сети: геометрия, приводы и цели наблюдений."""
from mission_planner.scenarios.input_forms import intent_form, number, object_fields


def antenna_input_form():
    """Поля существующего AntennaTwin; ни каталог, ни ПВЗ не берутся из demo."""
    def vector(title, unit, size):
        return {'type': 'array', 'title': title, 'minItems': size, 'maxItems': size,
                'items': number('Компонента', unit)}
    identifier = {'type': 'string', 'title': 'Идентификатор', 'minLength': 1}
    station = object_fields('Станция', {
        'station_id': identifier,
        'name': {'type': 'string', 'title': 'Название'},
        'ecef_m': vector('Координаты ECEF: X, Y, Z', 'm', 3),
        'initial_state': object_fields('Положение в начале сеанса', {
            'az_deg': number('Азимут', 'deg'), 'el_deg': number('Угол места', 'deg'),
        }, ('az_deg', 'el_deg')),
        'az_limits_deg': vector('Пределы азимута: нижний, верхний', 'deg', 2),
        'el_limits_deg': vector('Пределы угла места: нижний, верхний', 'deg', 2),
        'min_elevation_deg': number('Минимальная высота источника', 'deg', minimum=-90, maximum=90),
        'max_az_speed_deg_s': number('Предельная скорость азимута', 'deg/s', exclusiveMinimum=0),
        'max_el_speed_deg_s': number('Предельная скорость угла места', 'deg/s', exclusiveMinimum=0),
        'az_acceleration_deg_s2': number('Ускорение азимута', 'deg/s2', exclusiveMinimum=0),
        'el_acceleration_deg_s2': number('Ускорение угла места', 'deg/s2', exclusiveMinimum=0),
        'settle_s': number('Успокоение после наведения', 's', minimum=0),
        'available': {'type': 'boolean', 'title': 'Доступна для наблюдений', 'default': True},
    }, ('station_id', 'ecef_m', 'initial_state', 'az_limits_deg', 'el_limits_deg',
        'min_elevation_deg', 'max_az_speed_deg_s', 'max_el_speed_deg_s',
        'az_acceleration_deg_s2', 'el_acceleration_deg_s2', 'settle_s'))
    source = object_fields('Источник ICRF', {
        'source_id': identifier,
        'ra_rad': number('Прямое восхождение', 'rad', minimum=0, maximum=6.283185307179586),
        'dec_rad': number('Склонение', 'rad', minimum=-1.5707963267948966, maximum=1.5707963267948966),
        'frame': {'const': 'ICRF', 'default': 'ICRF', 'x-hidden': True},
        'enabled': {'type': 'boolean', 'title': 'Использовать источник', 'default': True},
    }, ('source_id', 'ra_rad', 'dec_rad', 'frame'))
    objective = object_fields('Критерий', {
        'name': {'type': 'string', 'title': 'Название критерия', 'minLength': 1},
        'source': {'type': 'string', 'title': 'Откуда взять показатель',
                   'enum': ['planning', 'twin', 'science', 'robustness']},
        'metric': {'type': 'string', 'title': 'Показатель', 'minLength': 1,
                   'description': 'Например, scheduled_time_s, resource_time_s или target_count для planning.'},
        'unit': {'type': 'string', 'title': 'Единица', 'minLength': 1},
        'direction': {'type': 'string', 'title': 'Направление улучшения', 'enum': ['max', 'min']},
    }, ('name', 'source', 'metric', 'unit', 'direction'))
    config = object_fields('Физические входы сети', {
        'stations': {'type': 'array', 'title': 'Станции', 'items': station, 'minItems': 3,
                     'x-unique-key': 'station_id',
                     'description': 'Стандартный режим выбранной модели сети требует не менее трёх станций.'},
        'sources': {'type': 'array', 'title': 'Источники', 'items': source, 'minItems': 1, 'x-unique-key': 'source_id'},
        'eop': object_fields('Параметры вращения Земли', {
            'xp_rad': number('Полюс X', 'rad'), 'yp_rad': number('Полюс Y', 'rad'),
            'dut1_s': number('UT1 − UTC', 's'),
        }, ('xp_rad', 'yp_rad', 'dut1_s')),
        'minimum_stations_per_science_scan': {'type': 'integer', 'title': 'Минимум станций на скан', 'minimum': 3},
        'scan_duration_range_s': vector('Длительность скана: минимум, максимум', 's', 2),
        'geometry_step_s': number('Шаг проверки геометрии', 's', exclusiveMinimum=0),
        'planning_metrics': object_fields('Действия, учитываемые в критериях расписания', {
            'action_kinds': {'type': 'array', 'title': 'Виды действий', 'minItems': 1, 'uniqueItems': True,
                             'items': {'type': 'string', 'title': 'Вид действия', 'enum': ['science_scan']}},
        }, ('action_kinds',)),
        'objectives': {'type': 'array', 'title': 'Критерии сравнения', 'items': objective, 'minItems': 1},
    }, ('stations', 'sources', 'eop', 'minimum_stations_per_science_scan', 'scan_duration_range_s',
        'geometry_step_s', 'planning_metrics', 'objectives'))
    return intent_form(title='Наблюдения собственной антенной сети', scenario='antennaarray',
        frame='ICRF', config_schema=config, twin='antenna', goal_kinds=('science_scan',),
        source_options={'path': ['scenario', 'config', 'sources'], 'value': 'source_id'},
        resource_options={'path': ['scenario', 'config', 'stations'], 'value': 'station_id', 'label': 'name'})
