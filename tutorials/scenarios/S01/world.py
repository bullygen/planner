# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
# Начало задано по UTC. Интервал расчёта, шаг интегрирования и период
# записи телеметрии указаны в секундах. Сетку планирования задаёт L2.
# Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
# Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
# Программа наблюдений ниже может явно заменить его наведением на цель.
# angular_velocity. rad/s в осях корпуса.
# inertia_tensor. Главные моменты, kg*m^2.
# mass. Масса аппарата в сборе, кг.
# Плоские поверхности в осях корпуса: центры в m относительно центра
# масс, единичные нормали, площади в m^2. Оптические коэффициенты
# reflectivity/specularity безразмерны и не являются КПД батареи.
# Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
# Это геометрия для сил/моментов излучения. Электрический баланс
# определяется отдельными, явно заданными параметрами resources.
# Одна запись parameters описывает пирамиду из четырёх маховиков.
# Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
# initial_speed. Четыре скорости, rad/s.
# speed_limit. rad/s; предел момента H=Izz*speed_limit.
# dump_speed. dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
# Ноль не означает выключение привода; задавайте параметры явно.
# control_order. Маховики; второй орган выключен.
# Команды stop/scan/slew/dump задаются программой опыта отдельно.
# Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
# секунды координации, эфемериды, гравитационные константы и магнитное поле.
# Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
# RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
# cryogenic_receiver_groups. Явная зависимость этих каналов от охлаждения.
# Учебный калибратор смещён на 0,25° по прямому восхождению.
# Координаты станции. ITRF2014, эпоха 2010.0.
# Межосевое смещение, м (геодезическая съёмка).
# Координаты ITRF2014 и межосевые смещения из геодезической съёмки сети.
# IVS 2014, HartRAO, табл. 1. Ускорения, начальное положение, settle — входы опыта.
# Состав групп задаёт порядок сканов. Время подготовки направления
# зависит от состояния аппарата и привода станции на выбранном префиксе.
# Достаточно одного видимого интервала для экспозиции; выбор времени остаётся у GDS.
# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
# Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.
# Три наземные станции и бортовой GP3. Чувствительность, небо и точность калибровки учебные.
# Вернуть совместную программу сканов и поворотов с запасом орбиты для ARIADNA.
#
# ephemeris_path — местный файл JPL; eop_path — местный C04 рядом с каталогами.
# Если EOP не передан, используется комплект ariadna_data. Выбирается первая
# из явно заданных станций, видящая учебную цель на всём интервале скана.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('space-ground-array', inputs=world_inputs())
    world.settings(
        system_id='Интерферометр космос–Земля',
        epoch_utc='2014-08-23T08:29:43.000Z',
        horizon_s=600.0,
    )
    target_quaternion_wxyz = [0.9168372605005372, -0.07572877287349274, 0.20957956765639965, 0.3312868780043996]
    target_quaternion_wxyz_2 = [0.9175578338658449, -0.07527136132759028, 0.20974428331627962, 0.3292858625745269]
    recording_streams = [
        {
            'bits_per_sample': 2,
            'group_fractions': [0.0, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0],
            'representation': 'real',
            'sample_rate_hz': 4000000000.0,
            'streams': 2,
        },
    ]
    world.model(
        name='svlbi-demo',
        kind='svlbi',
        time_quantum_s=1.0,
        frame='ICRF',
        time_scale='UTC',
        sandbox=True,
        engines={
            'outer': 'nsga',
            'scheduler': 'gds',
            'twin': 'soap',
            'observation': 'visibility',
            'science': 'image',
        },
        seed=42,
        config={
            'array_id': 'tutorial-space-ground-baseline',
            'constraints': world.sequence(
                goals=[
                    'service-for-svlbi-batch:science-0',
                    'svlbi-batch:science-0',
                    'service-for-svlbi-batch:science-1',
                    'svlbi-batch:science-1',
                    'service-for-svlbi-batch:science-2',
                    'svlbi-batch:science-2',
                    'service-for-svlbi-batch:calibration-0',
                    'svlbi-batch:calibration-0',
                    'service-for-svlbi-batch:science-3',
                    'svlbi-batch:science-3',
                ],
                immediate=[
                    'svlbi-batch:science-0',
                    'svlbi-batch:science-1',
                    'svlbi-batch:science-2',
                    'svlbi-batch:calibration-0',
                    'svlbi-batch:science-3',
                ],
                minimum_gap=0.0 * u.s,
            ),
            'description': 'SOAP integration sandbox; не flight acceptance и не годовая программа',
            'eop': {'dut1_s': 0.0, 'xp_rad': 0.0, 'yp_rad': 0.0},
            'gds': {'iterations': 30, 'repair_steps': 20, 'restarts': 1},
            'geometry_step_s': 5.0,
            'ground_drive': {'engine': 'antenna', 'profile': 'continuous-tracking-v3'},
            'objectives': [
                {
                    'direction': 'max',
                    'metric': 'scheduled_time_s',
                    'name': 'scheduled_time',
                    'source': 'planning',
                    'unit': 's',
                },
                {
                    'direction': 'max',
                    'metric': 'battery_reserve_margin_ah',
                    'name': 'battery_margin',
                    'reduction': 'min',
                    'source': 'telemetry',
                    'unit': 'Ah',
                },
            ],
            'orientation': {
                'ephemeris': 'astropy_builtin',
                'frame': 'geometric_ICRF',
                'max_anti_body_angle_deg': {'Earth': 80.0, 'Moon': 80.0, 'Sun': 80.0},
                'provenance': {'shield_geometry_confirmed': False, 'synthetic': True},
                'safety_buffer_deg': 0.05,
                'shield_face_constraints': [],
                'telescope_axis_body': [1.0, 0.0, 0.0],
            },
            'planning_metrics': {'action_kinds': ['science_scan']},
            'receiver_bands': {
                'GP2': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [33.0, 50.0]},
                'GP3': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [84.0, 116.0]},
                'GP4': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [211.0, 275.0]},
                'GP5': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [300.0, 373.0]},
            },
            'resources': {
                'base_power_w': [{'end_s': 600.0, 'start_s': 0.0, 'value': 700.0}],
                'battery': {
                    'bus_voltage_v': 28.0,
                    'capacity_ah': 70.0,
                    'charge_efficiency': 0.95,
                    'critical_ah': 10.0,
                    'discharge_efficiency': 0.95,
                    'initial_charge_ah': 60.0,
                    'reserve_ah': 20.0,
                },
                'cryocooler_available': True,
                'cryogenic_receiver_groups': ['GP4', 'GP5'],
                'formatter': {
                    'component_counts_by_mode': {},
                    'component_unit_power_w': {'ADC': 5.0, 'FPGA': 80.0, 'SSD': 11.0, 'processor_power': 40.0},
                    'idle_power_w': 40.0,
                    'receiver_groups': ['GP2', 'GP3', 'GP4', 'GP5'],
                },
                'initial_propellant_kg': 100.0,
                'integration_step_s': 5.0,
                'propellant_reserve_kg': 10.0,
                'provenance': {'flight_validated': False, 'kind': 'synthetic_fixture'},
                'solar_array': {
                    'area_m2': 8.17,
                    'bus_efficiency': 1.0,
                    'degradation_fraction': 0.3,
                    'efficiency_bol': 0.268,
                    'flight_value_confirmed': False,
                    'illumination_model': 'sun_tracking_unshadowed',
                    'solar_irradiance_w_m2': 1361.0,
                    'source': 'explicit_tutorial_inputs',
                },
                'storage': {
                    'capacity_bytes': [52800000000000.0] * 7,
                    'capacity_unit': 'decimal_TB',
                    'initial_used_bytes': [0.0] * 7,
                    'mapping': {'GP2': [0], 'GP3': [1, 2], 'GP4': [3, 4], 'GP5': [5, 6]},
                    'mapping_status': 'unconfirmed_scenario_input',
                },
                'thermal': {
                    'electrical_heat_fraction': 1.0,
                    'emissivity': 0.8,
                    'external_heat_w': 100.0,
                    'heat_capacity_j_k': 200000.0,
                    'initial_temperature_k': 290.0,
                    'max_step_s': 10.0,
                    'max_temperature_k': 330.0,
                    'min_temperature_k': 200.0,
                    'radiator_area_m2': 5.0,
                    'sink_temperature_k': 3.0,
                    'tolerance_k': 1e-06,
                },
            },
            'science': {
                'bands': {
                    'GP3': {
                        'bandwidth_hz': 1000000000.0,
                        'coherence_time_s': 5.0,
                        'correlator_efficiency': 0.9,
                        'frequency_hz': 100000000000.0,
                    },
                },
                'calibration_covariance_jy2': None,
                'delay_model': {
                    'block_s': 6.0,
                    'degree': 3,
                    'engine': 'ariadna',
                    'file_refs': {
                        'VLBI_atmload4_12.cat': world.input_file('VLBI_atmload4_12.cat'),
                        'VLBI_ocload_40.cat': world.input_file('VLBI_ocload_40.cat'),
                        'antenna-info.cat': world.input_file('antenna-info.cat'),
                        'eop': world.input_file('eop'),
                        'ephemeris': world.input_file('ephemeris'),
                    },
                    'orbit_frame': 'GCRS',
                    'orbit_max_gap_s': 1.0,
                    'sample_s': 1.0,
                    'stations': {
                        'HART15M': {
                            'axis_offset_m': 1.495,
                            'coordinate_epoch_mjd': 55197.0,
                            'mount': 'AZEL',
                            'name': 'HART15M',
                            'velocity_m_per_year': [-0.0011, 0.0193, 0.0163],
                        },
                    },
                },
                'dense_budget': {
                    'max_covariance_elements': 16384,
                    'max_operator_elements': 4096,
                    'max_visibilities': 64,
                },
                'frequency_quadrature_order': 2,
                'geometry': {
                    'beam_grid': {'max_pixels': 9, 'pixel_direction_cosine': 1e-08, 'shape': [3, 3]},
                    'beam_weighting': 'equal_samples',
                    'max_samples': 64,
                    'sample_interval_s': 5.0,
                    'source_id': 'synthetic-image-source',
                },
                'reconstruction': {'max_iterations': 200, 'ridge_precision_jy_minus2': 0.0, 'tolerance': 1e-10},
                'sky_model': {
                    'image_jy_per_pixel': [[0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]],
                    'max_dense_pixels': 9,
                    'pixel_direction_cosine': 1e-08,
                    'reference_frequency_hz': 100000000000.0,
                    'source_id': 'synthetic-image-source',
                    'spectral_index': 0.0,
                },
                'spacecraft_sefd_jy': {'GP3': 1000.0},
                'time_quadrature_order': 2,
            },
            'soap_payload': {
                'attitude_modes': {},
                'control_systems': {
                    'control_order': {'first': 'r', 'second': '0'},
                    'reaction_wheels': {
                        'count': 4,
                        'parameters': [
                            {
                                'acc_speed': 1.0,
                                'angles': [30.0, -90.0],
                                'dump_speed': 100.0,
                                'inertia': [0.013, 0.013, 0.02388],
                                'initial_speed': [0.0, 0.0, 0.0, 0.0],
                                'location': [0.0, 0.0, 0.0],
                                'mass': 5.0,
                                'pyramid_apex': 'X',
                                'speed_limit': 6280.0,
                            },
                        ],
                    },
                },
                'filenames': {
                    'egm_path': 'EGM2008.dat',
                    'eop_path': 'eop.txt',
                    'eph_path': 'de440.bsp',
                    'gm_path': 'gm_de440.tpc',
                    'igrf_path': '2015_2020_2025_igrf.dat',
                    'tls_path': 'naif0012.tls',
                },
                'forces': {
                    'gravity_force': True,
                    'gravity_torque': True,
                    'magnetic_torque': False,
                    'outer_gravity': True,
                    'solar_pressure_force': True,
                    'solar_pressure_torque': True,
                },
                'geometry': {
                    'polygons': {
                        'count': 3,
                        'parameters': [
                            {
                                'area': 6.4,
                                'normal': [-1.0, 0.0, 0.0],
                                'position': [-1.025, 0.0, 0.0],
                                'reflectivity': 0.8656,
                                'specularity': 0.134,
                            },
                            {
                                'area': 5.2,
                                'normal': [0.0, 0.0, 1.0],
                                'position': [0.0, 0.0, 1.265],
                                'reflectivity': 0.8656,
                                'specularity': 0.134,
                            },
                            {
                                'area': 21.7,
                                'normal': [-1.0, 0.0, 0.0],
                                'position': [0.0, 0.0, 2.931],
                                'reflectivity': 0.8656,
                                'specularity': 0.134,
                            },
                        ],
                    },
                    'solar_panels': {
                        'count': 2,
                        'parameters': [
                            {
                                'area': 14.86,
                                'normal': [-1.0, 0.0, 0.0],
                                'position': [0.0, -4.89, 0.0],
                                'rai': 1,
                                'reflectivity': 0.09,
                                'specularity': 1.0,
                            },
                            {
                                'area': 14.86,
                                'normal': [-1.0, 0.0, 0.0],
                                'position': [0.0, 4.89, 0.0],
                                'rai': 1,
                                'reflectivity': 0.09,
                                'specularity': 1.0,
                            },
                        ],
                    },
                },
                'simulation': {
                    'input_statistics': False,
                    'interval': 600.0,
                    'output_step': 1.0,
                    'start_time': '2014-08-23T08:29:43.000',
                    'step': 0.5,
                },
                'spacecraft': {
                    'angular_velocity': [0.0, 0.0, 0.0],
                    'inertia_tensor': [15560.0, 17560.0, 20560.0],
                    'mass': 3236.0,
                    'quaternion': [
                        0.9175578338658449,
                        -0.07527136132759028,
                        0.20974428331627962,
                        0.3292858625745269,
                    ],
                    'state_vector': [-81992.508, 284161.026, -51280.062, -0.412511, 0.287488, 0.34501],
                },
            },
            'soap_timeout_s': 15.0,
            'sources': [
                {
                    'dec_rad': -0.44945709279687773,
                    'enabled': True,
                    'frame': 'ICRF',
                    'provenance': {'synthetic': True},
                    'ra_rad': 0.6891133684226054,
                    'source_id': 'synthetic-image-source',
                },
                {
                    'dec_rad': -0.44945709279687773,
                    'enabled': True,
                    'frame': 'ICRF',
                    'provenance': {'ra_offset_deg': 0.25, 'synthetic': True},
                    'ra_rad': 0.6934766915525912,
                    'source_id': 'synthetic-calibrator',
                },
            ],
            'stations': [
                {
                    'availability': [[0.0, 600.0]],
                    'available': True,
                    'az_acceleration_deg_s2': 0.6,
                    'az_limits_deg': [-180.0, 540.0],
                    'bands': ['GP3'],
                    'drive_mount': 'AZEL',
                    'ecef_m': [5085490.8006, 2668161.4281, -2768692.6691],
                    'el_acceleration_deg_s2': 0.4,
                    'el_limits_deg': [5.0, 90.0],
                    'initial_state': {'az_deg': 180.0, 'el_deg': 45.0},
                    'max_az_speed_deg_s': 2.0,
                    'max_el_speed_deg_s': 1.0,
                    'min_elevation_deg': 10.0,
                    'name': 'HART15M',
                    'provenance': {
                        'acceleration_and_settle': 'synthetic',
                        'availability': 'declared tutorial interval',
                        'coordinates': 'ITRF2014 at 2010.0, table 2.3',
                        'drive_rates': 'IVS HartRAO 2014, table 1',
                        'sefd': 'explicit synthetic sensitivity',
                        'synthetic': True,
                    },
                    'sefd_jy': {'GP3': 2200.0},
                    'settle_s': 2.0,
                    'station_id': 'HART15M',
                },
            ],
            'svlbi_receivers': {
                'HART15M-GP3': {'band': 'GP3', 'carrier': 'station:HART15M'},
                'space-GP3': {'band': 'GP3', 'carrier': 'spacecraft'},
            },
            'transition': {
                'angular_rate_tolerance_rad_s': 1e-05,
                'idle_hold_parameters': {'additional_power_w': 0.0},
                'max_native_evaluations': 40,
                'routine_parameters': {'additional_power_w': 0.0},
            },
            'wheel_momentum_limits_nms': [149.9664, 149.9664, 149.9664, 149.9664],
        },
    )
    world.goal_series(
        kind='service_scan',
        exposure=2.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'additional_power_w': 20.0,
            'batch_anchor_goal_id': 'svlbi-batch:science-0',
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': False,
            'requires_pointing': True,
            'soap': {'kind': 'stop'},
        },
        goals=[
            {
                'name': 'service-for-svlbi-batch:calibration-0',
                'target_id': 'synthetic-calibrator',
                'parameters': {
                    'services_goal_id': 'svlbi-batch:calibration-0',
                    'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz),
                },
            },
            {
                'name': 'service-for-svlbi-batch:science-0',
                'target_id': 'synthetic-image-source',
                'parameters': {
                    'services_goal_id': 'svlbi-batch:science-0',
                    'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz_2),
                },
            },
            {
                'name': 'service-for-svlbi-batch:science-1',
                'target_id': 'synthetic-image-source',
                'parameters': {
                    'services_goal_id': 'svlbi-batch:science-1',
                    'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz_2),
                },
            },
            {
                'name': 'service-for-svlbi-batch:science-2',
                'target_id': 'synthetic-image-source',
                'parameters': {
                    'services_goal_id': 'svlbi-batch:science-2',
                    'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz_2),
                },
            },
            {
                'name': 'service-for-svlbi-batch:science-3',
                'target_id': 'synthetic-image-source',
                'parameters': {
                    'services_goal_id': 'svlbi-batch:science-3',
                    'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz_2),
                },
            },
        ],
    )
    world.goal(
        name='svlbi-batch:calibration-0',
        target_id='synthetic-calibrator',
        kind='calibration_scan',
        exposure=10.0 * u.s,
        resources=['spacecraft', 'station:HART15M'],
        priority=1.0,
        optional=False,
        parameters={
            'bands': ['GP3'],
            'batch_anchor_goal_id': 'svlbi-batch:science-0',
            'batch_id': 'svlbi-batch',
            'calibrates_goal_ids': ['svlbi-batch:science-0', 'svlbi-batch:science-1', 'svlbi-batch:science-2'],
            'ground_station_ids': ['HART15M'],
            'partial_science_allowed': False,
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': True,
            'recording_streams': deepcopy(recording_streams),
            'scientific_value': 1.0,
            'service_goal_id': 'service-for-svlbi-batch:calibration-0',
            'soap': {'kind': 'stop'},
            'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz),
            'urgency': 0.0,
        },
    )
    world.goal_series(
        target_id='synthetic-image-source',
        kind='science_scan',
        exposure=10.0 * u.s,
        resources=['spacecraft', 'station:HART15M'],
        priority=1.0,
        optional=False,
        parameters={
            'bands': ['GP3'],
            'batch_anchor_goal_id': 'svlbi-batch:science-0',
            'batch_id': 'svlbi-batch',
            'ground_station_ids': ['HART15M'],
            'partial_science_allowed': False,
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': True,
            'recording_streams': deepcopy(recording_streams),
            'scientific_value': 1.0,
            'soap': {'kind': 'stop'},
            'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz_2),
            'urgency': 0.0,
        },
        goals=[
            {
                'name': 'svlbi-batch:science-0',
                'parameters': {
                    'calibration_goal_id': 'svlbi-batch:calibration-0',
                    'scan_index': 0,
                    'service_goal_id': 'service-for-svlbi-batch:science-0',
                },
            },
            {
                'name': 'svlbi-batch:science-1',
                'parameters': {
                    'calibration_goal_id': 'svlbi-batch:calibration-0',
                    'scan_index': 1,
                    'service_goal_id': 'service-for-svlbi-batch:science-1',
                },
            },
            {
                'name': 'svlbi-batch:science-2',
                'parameters': {
                    'calibration_goal_id': 'svlbi-batch:calibration-0',
                    'scan_index': 2,
                    'service_goal_id': 'service-for-svlbi-batch:science-2',
                },
            },
            {
                'name': 'svlbi-batch:science-3',
                'parameters': {'scan_index': 3, 'service_goal_id': 'service-for-svlbi-batch:science-3'},
            },
        ],
    )
    world.place(title='Орбитальный телескоп')
    world.place(
        station='HART15M',
        name='station:HART15M',
    )
    world.place(
        instrument='space-GP3',
        on='spacecraft',
        title='Приёмник GP3, борт',
    )
    world.place(
        instrument='HART15M-GP3',
        on='station:HART15M',
        title='Приёмник GP3, HART15M',
    )
    world.place(source='synthetic-image-source')
    world.place(source='synthetic-calibrator')
    world.observe_goals(
        goals=[
            'svlbi-batch:science-0',
            'svlbi-batch:science-1',
            'svlbi-batch:science-2',
            'svlbi-batch:calibration-0',
            'svlbi-batch:science-3',
        ],
        instrument_ids=['space-GP3', 'HART15M-GP3'],
    )
    return world


def world_inputs():
    return {
        'input_files': {
            'VLBI_atmload4_12.cat': {
                'isactive': True,
                'media_type': 'text/plain',
                'name': 'project-input-3633d160e1a7f103',
                'payload_refs': {},
                'provenance': {},
                'relative_path': 'objects/sha256/36/3633d160e1a7f10330bd61d60f2b61043bdc64fb28476d38b5f5f52c36ec71a2',
                'role': 'project-input',
                'sha256': '3633d160e1a7f10330bd61d60f2b61043bdc64fb28476d38b5f5f52c36ec71a2',
                'size_bytes': 39451,
                'type': 'ArtifactRef',
            },
            'VLBI_ocload_40.cat': {
                'isactive': True,
                'media_type': 'text/plain',
                'name': 'project-input-df1b787eef346556',
                'payload_refs': {},
                'provenance': {},
                'relative_path': 'objects/sha256/df/df1b787eef346556ec5e28e5b42f0aea3c828e512ea64e3e114e7eb7bc4c4405',
                'role': 'project-input',
                'sha256': 'df1b787eef346556ec5e28e5b42f0aea3c828e512ea64e3e114e7eb7bc4c4405',
                'size_bytes': 137510,
                'type': 'ArtifactRef',
            },
            'antenna-info.cat': {
                'isactive': True,
                'media_type': 'text/plain',
                'name': 'project-input-e4c1fce023cdb689',
                'payload_refs': {},
                'provenance': {},
                'relative_path': 'objects/sha256/e4/e4c1fce023cdb689761e2aa60f7ba3e42da082094320f3e89b50a1ef7f472fb5',
                'role': 'project-input',
                'sha256': 'e4c1fce023cdb689761e2aa60f7ba3e42da082094320f3e89b50a1ef7f472fb5',
                'size_bytes': 85979,
                'type': 'ArtifactRef',
            },
            'eop': {
                'isactive': True,
                'media_type': 'text/plain',
                'name': 'project-input-632cbf01c825c74e',
                'payload_refs': {},
                'provenance': {},
                'relative_path': 'objects/sha256/63/632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                'role': 'project-input',
                'sha256': '632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                'size_bytes': 3478920,
                'type': 'ArtifactRef',
            },
            'ephemeris': {
                'isactive': True,
                'media_type': 'application/octet-stream',
                'name': 'project-input-ddd474135f5322c1',
                'payload_refs': {},
                'provenance': {},
                'relative_path': 'objects/sha256/dd/ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b',
                'role': 'project-input',
                'sha256': 'ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b',
                'size_bytes': 112720608,
                'type': 'ArtifactRef',
            },
        },
        'precedence': {
            'service-for-svlbi-batch:science-0': {
                'svlbi-batch:science-0': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-svlbi-batch:science-0',
                    'owner': 'scenario',
                },
            },
            'svlbi-batch:science-0': {
                'service-for-svlbi-batch:science-1': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-service-for-svlbi-batch:science-1',
                    'owner': 'scenario',
                },
            },
            'service-for-svlbi-batch:science-1': {
                'svlbi-batch:science-1': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-svlbi-batch:science-1',
                    'owner': 'scenario',
                },
            },
            'svlbi-batch:science-1': {
                'service-for-svlbi-batch:science-2': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-service-for-svlbi-batch:science-2',
                    'owner': 'scenario',
                },
            },
            'service-for-svlbi-batch:science-2': {
                'svlbi-batch:science-2': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-svlbi-batch:science-2',
                    'owner': 'scenario',
                },
            },
            'svlbi-batch:science-2': {
                'service-for-svlbi-batch:calibration-0': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-service-for-svlbi-batch:calibration-0',
                    'owner': 'scenario',
                },
            },
            'service-for-svlbi-batch:calibration-0': {
                'svlbi-batch:calibration-0': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-svlbi-batch:calibration-0',
                    'owner': 'scenario',
                },
            },
            'svlbi-batch:calibration-0': {
                'service-for-svlbi-batch:science-3': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-service-for-svlbi-batch:science-3',
                    'owner': 'scenario',
                },
            },
            'service-for-svlbi-batch:science-3': {
                'svlbi-batch:science-3': {
                    'approval_state': 'draft',
                    'evidence_refs': ['vision_svlbi:scan-calibration'],
                    'kind': 'hard',
                    'name': 'before-svlbi-batch:science-3',
                    'owner': 'scenario',
                },
            },
        },
        'model_headers': {
            'svlbi-demo': {
                'model': {
                    'provenance': {
                        'calibration': 'linked offset calibration after each triplet; synthetic post-calibration covariance',
                        'production_configuration': False,
                        'purpose': 'full_soap_ariadna_visibility_api_example',
                        'scientific_acceptance': False,
                    },
                },
                'scenario': {
                    'name': 'svlbi-demo',
                    'goal_reference_fields': {
                        'batch_anchor_goal_id': 'one',
                        'calibrates_goal_ids': 'many',
                        'calibration_goal_id': 'one',
                        'dump_goal_id': 'one',
                        'hold_for': 'one',
                        'service_goal_id': 'one',
                        'services_goal_id': 'one',
                        'stabilization_goal_id': 'one',
                        'transition_to': 'one',
                    },
                },
                'profile': {'name': 'svlbi'},
                'collection': {'name': 'svlbi-batch'},
            },
        },
    }


if __name__ == "__main__":
    world = make_world()
