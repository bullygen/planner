"""Форма собственной антенной сети: геометрия, приводы и цели наблюдений."""
from planner.plugins.experiment.input_forms import intent_form, number, object_fields, physical_input_form


def instrument_form():
    """Explicit mounting, availability and installed measurement model parameters."""
    from planner.plugins.experiment.input_forms import vector_fields
    model = object_fields('Установленная модель измерения', {
        'observation': {'type': 'string', 'title': 'ID генератора L4.generate', 'minLength': 1},
        'parameters': {'type': 'object', 'title': 'Параметры модели', 'x-json': True},
        'science': {'type': 'string', 'title': 'ID обработчика L4.infer', 'minLength': 1},
        'science_config': {'type': 'object', 'title': 'Научные входы модели', 'x-json': True},
    }, ('observation', 'parameters'))
    return object_fields('Прибор на антенне', {
        'title': {'type': 'string', 'title': 'Название прибора', 'minLength': 1},
        'carrier_id': {'type': 'string', 'title': 'Антенна-носитель', 'minLength': 1,
                       'x-options-from': {'path': ['scenario', 'config', 'stations'], 'value': 'station_id', 'label': 'name'}},
        'mount': object_fields('Размещение относительно антенны', {
            'position_m': vector_fields('Положение', ['X', 'Y', 'Z'], 'm'),
            'quaternion_wxyz': vector_fields('Поворот: ось X прибора вдоль оси наблюдения', ['w', 'x', 'y', 'z'], '1'),
        }, ('position_m', 'quaternion_wxyz')),
        'observation_contract': object_fields('Ограничения прибора', {
            'available': {'type': ['boolean', 'null'], 'title': 'Доступен',
                          'description': 'Неизвестная доступность не разрешает исполнение.'},
            'unavailable': {'type': 'array', 'title': 'Интервалы недоступности',
                            'items': vector_fields('Интервал', ['Начало', 'Конец'], 's')},
            'exclusive_resources': {'type': 'array', 'title': 'Исключительные ресурсы носителя', 'uniqueItems': True,
                                    'description': 'Имена локальны носителю; одинаковое имя на разных антеннах не объединяет оборудование.',
                                    'items': {'type': 'string', 'minLength': 1}},
        }, ('available', 'unavailable', 'exclusive_resources')),
        'measurement_model': {'title': 'Цифровой двойник прибора для измерений',
                              'anyOf': [{'type': 'null', 'title': 'Не задан'}, model]},
    }, ('title', 'carrier_id', 'mount', 'observation_contract', 'measurement_model'))


def antenna_input_form(*, program=True):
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
        'receiver': object_fields('Приём данных с аппарата', {
            'capacity_bps': number('Суммарная цифровая ёмкость приёмника', 'bit/s', exclusiveMinimum=0),
            'capacity_source': {'type': 'string', 'title': 'Источник значения ёмкости', 'minLength': 1},
        }, ('capacity_bps', 'capacity_source')),
        'visibility_numerics': object_fields('Численная проверка движущейся цели', {
            'angular_speed_bound_rad_s': number('Верхняя граница скорости направления', 'rad/s', exclusiveMinimum=0),
        }, ('angular_speed_bound_rad_s',)),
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
        'stations': {'type': 'array', 'title': 'Станции', 'items': station, 'minItems': 1,
                     'x-unique-key': 'station_id',
                     'description': 'Минимум участников задаётся отдельно; научную достаточность проверяет выбранный L4.'},
        'system_instruments': {'type': 'object', 'title': 'Отдельные приборы', 'additionalProperties': instrument_form(),
                               'description': 'Ключи — ID приборов. Без этого поля сохраняется прежняя объединённая роль станции.'},
        'sources': {'type': 'array', 'title': 'Источники', 'items': source, 'minItems': 1 if program else 0, 'x-unique-key': 'source_id'},
        'eop': object_fields('Параметры вращения Земли', {
            'xp_rad': number('Полюс X', 'rad'), 'yp_rad': number('Полюс Y', 'rad'),
            'dut1_s': number('UT1 − UTC', 's'),
        }, ('xp_rad', 'yp_rad', 'dut1_s')),
        'minimum_stations_per_science_scan': {'type': 'integer', 'title': 'Минимум станций на скан', 'minimum': 1},
        'scan_duration_range_s': vector('Длительность скана: минимум, максимум', 's', 2),
        'geometry_step_s': number('Шаг проверки геометрии', 's', exclusiveMinimum=0),
        'planning_metrics': object_fields('Действия, учитываемые в критериях расписания', {
            'action_kinds': {'type': 'array', 'title': 'Виды действий', 'minItems': 1, 'uniqueItems': True,
                             'items': {'type': 'string', 'title': 'Вид действия', 'enum': ['science_scan']}},
        }, ('action_kinds',)),
        'objectives': {'type': 'array', 'title': 'Критерии сравнения', 'items': objective, 'minItems': 1},
    }, ('stations', 'sources', 'eop', 'minimum_stations_per_science_scan', 'scan_duration_range_s',
        'geometry_step_s', 'planning_metrics', 'objectives'))
    if not program:
        config['properties']['stations']['description'] = 'Одна или несколько станций; число участников выбирается в условиях опыта.'
        for key in ('planning_metrics', 'objectives'):
            del config['properties'][key]
            config['required'].remove(key)
        return physical_input_form(title='Физическая модель антенн и приёма данных', scenario='antennaarray',
            frame='ICRF', config_schema=config, twin='antenna', validate=validate_receiver_inputs)
    form = intent_form(title='Наблюдения собственной антенной сети', scenario='antennaarray',
        frame='ICRF', config_schema=config, twin='antenna', goal_kinds=('science_scan',),
        source_options={'path': ['scenario', 'config', 'sources'], 'value': 'source_id'},
        resource_options={'path': ['scenario', 'config', 'stations'], 'value': 'station_id', 'label': 'name'})
    goal = form.schema['properties']['goals']['properties']['items']['additionalProperties']
    goal['properties']['parameters'] = object_fields('Приборы наблюдения', {
        'instrument_ids': {'type': 'array', 'title': 'ID выбранных приборов', 'minItems': 1, 'uniqueItems': True,
                           'items': {'type': 'string', 'minLength': 1}},
    })
    from dataclasses import replace
    return replace(form, validate=validate_receiver_inputs)


def validate_receiver_inputs(data):
    """Приём от движущейся цели требует явной численной границы видимости."""
    from planner.domain import ExperimentIntent
    from planner.errors import PlannerError
    from planner.plugins.experiment.antenna.instruments import instrument_definitions
    from planner.plugins.experiment.antenna.system_transfers import receiver_configuration
    instrument_definitions(ExperimentIntent.from_dict(data))
    for index, station in enumerate(data['scenario']['config']['stations']):
        if receiver_configuration(station) is not None and not station.get('visibility_numerics', {}).get('angular_speed_bound_rad_s'):
            raise PlannerError('INPUT_FORM_VALUE_INVALID', 'Для приёма данных задайте границу скорости движущегося направления.',
                field=['scenario', 'config', 'stations', index, 'visibility_numerics', 'angular_speed_bound_rad_s'])
