"""Shared external-delay input descriptions for terrestrial and space VLBI."""

from planner.domain.configuration_help import section


def entries():
    common = dict(owner='ScenarioSnapshot', scenarios=('antennaarray', 'svlbi'), layer='L4',
                  guide='external_modules/ARIADNA.md')
    return [
        *section(**common, prefix='config.science.delay_model', fields={
            'engine': ('Полная внешняя модель задержек: ariadna. Выбор научного профиля выполняется отдельно.', None),
            'ephemeris_path': ('Локальный бинарный файл JPL для DEPHEM. Содержимое входит в provenance и ключ кэша.', None),
            'eop_path': ('EOP C04 с покрытием эпохи и опорных дней; рядом нужны три каталога ARIADNA.', None),
            'stations': ('CFX-параметры наземных станций, ключи соответствуют station_id массива.', None),
            'block_s': ('Длительность полиномиального блока внешней модели.', 's'),
            'sample_s': ('Шаг вычислительной сетки внешней модели.', 's'),
            'degree': ('Степень полинома задержки и UVW; coefficients вычисляет ARIADNA.', '1'),
        }),
        *section(**common, prefix='config.science.delay_model.stations.*', fields={
            'name': ('Имя наземной станции в каталогах ARIADNA; координаты берутся из её ecef_m.', None),
            'velocity_m_per_year': ('Три скорости изменения ITRF координат относительно опорной эпохи.', 'm/yr'),
            'coordinate_epoch_mjd': ('Опорная эпоха ITRF координат станции, Modified Julian Date.', 'd'),
            'axis_offset_m': ('Явное смещение осей монтировки станции.', 'm'),
            'mount': ('Тип монтировки: AZEL, EQUA, XYEW либо XYNS.', None),
        }),
        *section(**{**common, 'scenarios': ('antennaarray',)}, prefix='config.science.delay_model.derivative_steps', fields={
            'xp_rad': ('Положительный шаг центральной производной по xp: две полные оценки ARIADNA.', 'rad'),
            'yp_rad': ('Положительный шаг центральной производной по yp: две полные оценки ARIADNA.', 'rad'),
            'ut1_s': ('Положительный шаг центральной производной по UT1: две полные оценки ARIADNA.', 's'),
        }),
        *section(**{**common, 'scenarios': ('antennaarray',)}, prefix='config.science.delay_model', fields={
            'file_refs': ('Закреплённые ArtifactRef пяти файлов: ephemeris, eop, VLBI_ocload_40.cat, VLBI_atmload4_12.cat и antenna-info.cat.', None),
        }),
        *section(**{**common, 'scenarios': ('svlbi',)}, prefix='config.science.delay_model', fields={
            'orbit_frame': ('GCRS: геоцентрические небесные положения L3 передаются в API ARIADNA непосредственно.', None),
            'orbit_max_gap_s': ('Максимально допустимый промежуток между отсчётами орбиты. Экстраполяция запрещена.', 's'),
            'tropo': ('Включить тропосферные поправки полной внешней модели; по умолчанию true.', None),
        }),
    ]
