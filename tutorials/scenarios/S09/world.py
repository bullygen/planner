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
# XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
# XYZ и параметры CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
# Сохранённые вызовы передавали добавочное время до первого срока доставки.
# У обоих бортов одна возможность связи после записи и один срок доставки.
# Только GDS назначает порядок и моменты контактов с общей станцией.
# Каждый новый контакт доставляет запись именно своего цикла.
# Перед первым сеансом привод наземной антенны выходит из заданного стояночного положения.
# В этом опыте для доставки нужна одна станция. Состав и нативная модель
# описывают один и тот же комплект установленных приборов.
# Отдельные наземные сканы в этой постановке не наблюдают VLBI-цель.
# Станция ground-a обслуживает оба канала доставки.
# Две независимые орбиты, одна станция и по одной записи от каждого борта.
# Общий интервал сеанса и срок поступления задаются как условия опыта.
# Переходы между полями и наведение на КА проверяются по кинематике.
# У реального потока 1000 отсчётов/с. Коррелируем 400 Гц в полосе GP2.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('space-space-array', inputs=world_inputs())
    world.settings(
        system_id='space-space-interferometer',
        epoch_utc='2014-08-23T08:29:43.000Z',
        horizon_s=255.0,
    )
    eop = {
        'dut1_s': -0.32352081563194507,
        'xp_rad': 1.0157944529765948e-06,
        'yp_rad': 1.7061985086937936e-06,
    }
    objectives = [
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
    ]
    orientation = {
        'ephemeris': 'astropy_builtin',
        'frame': 'geometric_ICRF',
        'max_anti_body_angle_deg': {'Earth': 80.0, 'Moon': 80.0, 'Sun': 80.0},
        'provenance': {'shield_geometry_confirmed': False, 'synthetic': True},
        'safety_buffer_deg': 0.05,
        'shield_face_constraints': [],
        'telescope_axis_body': [1.0, 0.0, 0.0],
    }
    parameter_registry = world.calibration(
        name='transport',
        status='not_calibrated',
        fidelity='parameter_only',
        scope='structural',
        values={
            'latency': 1.0 * u.s,
        },
        limits={
            'latency': [0.0 * u.s, 100.0 * u.s],
        },
        assumptions=['Constant logical transport latency; not propagation solver'],
    )
    receiver_bands = {
        'GP2': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [33.0, 50.0]},
        'GP3': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [84.0, 116.0]},
        'GP4': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [211.0, 275.0]},
        'GP5': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [300.0, 373.0]},
    }
    resources = {
        'base_power_w': [{'end_s': 255.0, 'start_s': 0.0, 'value': 700.0}],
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
            'delivery_clock': {
                'latency_parameter': 'latency',
                'model': 'common_receiver_constant_delay',
                'receiver_id': 'ground-a',
            },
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
    }
    control_systems = {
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
    }
    filenames = {
        'egm_path': 'EGM2008.dat',
        'eop_path': 'eop.txt',
        'eph_path': 'de440.bsp',
        'gm_path': 'gm_de440.tpc',
        'igrf_path': '2015_2020_2025_igrf.dat',
        'tls_path': 'naif0012.tls',
    }
    forces = {
        'gravity_force': True,
        'gravity_torque': True,
        'magnetic_torque': False,
        'outer_gravity': True,
        'solar_pressure_force': True,
        'solar_pressure_torque': True,
    }
    geometry = {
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
    }
    simulation = {
        'input_statistics': False,
        'interval': 255.0,
        'output_step': 1.0,
        'start_time': '2014-08-23T08:29:43.000',
        'step': 0.5,
    }
    sources = [
        {
            'dec_rad': -0.44945709279687773,
            'enabled': True,
            'frame': 'ICRF',
            'mode': 'point',
            'priority': 1.0,
            'provenance': {'synthetic': True},
            'ra_rad': 0.6891133684226054,
            'scientific_value': 1.0,
            'source_id': 'synthetic-point',
            'urgency': 0.0,
        },
        {
            'dec_rad': -0.44945709279687773,
            'enabled': True,
            'frame': 'ICRF',
            'mode': 'point',
            'priority': 1.0,
            'provenance': {'synthetic': True},
            'ra_rad': 0.6934766915525912,
            'scientific_value': 1.0,
            'source_id': 'point-source',
            'urgency': 0.0,
        },
    ]
    mount = {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]}
    transition = {
        'angular_rate_tolerance_rad_s': 1e-05,
        'idle_hold_parameters': {'additional_power_w': 0.0},
        'max_native_evaluations': 100,
        'routine_parameters': {'additional_power_w': 0.0},
    }
    world.model(
        name='transmitting-spacecraft',
        kind='spacecraft',
        time_quantum_s=1.0,
        frame='ICRF',
        time_scale='UTC',
        sandbox=True,
        engines={'outer': 'nsga', 'scheduler': 'gds', 'twin': 'soap'},
        seed=42,
        config={
            'constraints': [],
            'description': 'SOAP integration sandbox; не flight acceptance и не годовая программа',
            'eop': deepcopy(eop),
            'gds': {'iterations': 30, 'repair_steps': 20, 'restarts': 1},
            'objectives': objectives,
            'orientation': orientation,
            'parameter_registry': parameter_registry,
            'planning_metrics': {'action_kinds': ['point']},
            'receiver_bands': receiver_bands,
            'resources': resources,
            'soap_payload': {
                'attitude_modes': {},
                'control_systems': control_systems,
                'filenames': filenames,
                'forces': forces,
                'geometry': geometry,
                'simulation': simulation,
                'spacecraft': {
                    'angular_velocity': [0.0, 0.0, 0.0],
                    'inertia_tensor': [15560.0, 17560.0, 20560.0],
                    'mass': 3236.0,
                    'quaternion': [
                        0.9168372605005372,
                        -0.07572877287349274,
                        0.20957956765639965,
                        0.3312868780043996,
                    ],
                    'state_vector': [-81992.508, 284161.026, -51280.062, -0.412511, 0.287488, 0.34501],
                },
            },
            'soap_timeout_s': 120.0,
            'sources': sources,
            'system_instruments': {
                'receiver': {
                    'mount': deepcopy(mount),
                    'observation_contract': {
                        'instrument': {
                            'additional_power_w': 2.0,
                            'bands': ['GP2'],
                            'exclusive_resources': ['receiver'],
                            'name': 'synthetic-receiver',
                            'provenance': {'synthetic': True},
                            'recording_streams': [
                                {
                                    'bits_per_sample': 2,
                                    'correlation_channel': {
                                        'bandwidth_hz': 400.0,
                                        'frequency_hz': 40000000000.0,
                                        'polarization': 'R',
                                        'sefd_jy': 120.0,
                                    },
                                    'group_fractions': [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                                    'representation': 'real',
                                    'sample_rate_hz': 1000.0,
                                    'streams': 1,
                                },
                            ],
                        },
                        'partial_science_allowed': False,
                        'pointing_tolerance_rad': 0.0001,
                        'roll_rad': 0.0,
                    },
                    'title': 'Учебный приёмник',
                },
            },
            'system_transmitters': {
                'radio': {
                    'additional_power_w': 2.0,
                    'capacity_source': 'Учебный цифровой поток',
                    'channel_id': 'a',
                    'group_fractions': [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    'mount': {
                        'attitude_knowledge_deg': 0.01,
                        'axis_drive': {
                            'acceleration_deg_s2': [0.08, 0.06],
                            'initial_deg': [-116.47517653342294, -0.5190058901129002],
                            'max_speed_deg_s': [0.18, 0.12],
                            'prepoint_s': 122.0,
                            'source': 'Учебные пределы двух осей в системе крепления корпуса',
                        },
                        'az_limits_deg': [-360.0, 360.0],
                        'beam_deg': 2.0,
                        'el_limits_deg': [-90.0, 90.0],
                        'ground_min_elevation_deg': 10.0,
                        'max_direction_rate_deg_s': 0.25,
                        'mount_to_body_matrix': [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                        'rate_knowledge_deg_s': 0.001,
                    },
                    'rate_bps': 2000.0,
                    'title': 'Учебный передатчик',
                },
            },
            'transition': transition,
            'wheel_momentum_limits_nms': [149.9664, 149.9664, 149.9664, 149.9664],
        },
    )
    world.model(
        name='ground-network',
        kind='antennaarray',
        time_quantum_s=1.0,
        frame='',
        time_scale='UTC',
        sandbox=True,
        engines={'outer': 'nsga', 'scheduler': 'gds', 'twin': 'antenna'},
        seed=42,
        config={
            'eop': deepcopy(eop),
            'geometry_step_s': 0.5,
            'minimum_stations_per_science_scan': 1,
            'scan_duration_range_s': [1.0, 3.0],
            'sources': [
                {
                    'dec_rad': -0.168192174012817,
                    'frame': 'ICRF',
                    'ra_rad': 1.8598255312813672,
                    'source_id': 'ground-star',
                },
            ],
            'stations': [
                {
                    'az_acceleration_deg_s2': 5.0,
                    'az_limits_deg': [-180.0, 540.0],
                    'ecef_m': [5828113.732856488, -1631319.1965439469, -2006337.5789271682],
                    'el_acceleration_deg_s2': 5.0,
                    'el_limits_deg': [5.0, 90.0],
                    'initial_state': {'az_deg': 69.97511616581767, 'el_deg': 65.70806675038489},
                    'max_az_speed_deg_s': 10.0,
                    'max_el_speed_deg_s': 10.0,
                    'min_elevation_deg': 10.0,
                    'receiver': {
                        'beam_deg': 1.0,
                        'capacity_bps': 2000.0,
                        'capacity_source': 'Учебная цифровая ёмкость; без RF-бюджета',
                        'pointing_error_deg': 0.02,
                        'pointing_source': 'Учебный предел ошибки сопровождения на всём интервале',
                    },
                    'settle_s': 0.1,
                    'station_id': 'ground-a',
                    'visibility_numerics': {'angular_speed_bound_rad_s': 0.01},
                },
            ],
            'system_instruments': {
                'feed-ground-a': {
                    'carrier_id': 'ground-a',
                    'measurement_model': None,
                    'mount': deepcopy(mount),
                    'observation_contract': {
                        'available': True,
                        'exclusive_resources': ['front-end'],
                        'unavailable': [],
                    },
                    'title': 'Приёмник ground-a',
                },
            },
        },
    )
    world.model(
        name='second-spacecraft',
        kind='spacecraft',
        time_quantum_s=1.0,
        frame='ICRF',
        time_scale='UTC',
        sandbox=True,
        engines={'outer': 'nsga', 'scheduler': 'gds', 'twin': 'soap'},
        seed=42,
        config={
            'constraints': [],
            'description': 'SOAP integration sandbox; не flight acceptance и не годовая программа',
            'eop': deepcopy(eop),
            'gds': {'iterations': 30, 'repair_steps': 20, 'restarts': 1},
            'objectives': objectives,
            'orientation': orientation,
            'parameter_registry': parameter_registry,
            'planning_metrics': {'action_kinds': ['point']},
            'receiver_bands': receiver_bands,
            'resources': resources,
            'soap_payload': {
                'attitude_modes': {},
                'control_systems': control_systems,
                'filenames': filenames,
                'forces': forces,
                'geometry': geometry,
                'simulation': simulation,
                'spacecraft': {
                    'angular_velocity': [0.0, 0.0, 0.0],
                    'inertia_tensor': [15560.0, 17560.0, 20560.0],
                    'mass': 3236.0,
                    'quaternion': [
                        0.9170394610637824,
                        -0.07560073387960171,
                        0.20962578862543152,
                        0.3307267522168097,
                    ],
                    'state_vector': [-81991.508, 284161.026, -51280.062, -0.412511, 0.287488, 0.34501],
                },
            },
            'soap_timeout_s': 120.0,
            'sources': sources,
            'system_instruments': {
                'receiver': {
                    'mount': deepcopy(mount),
                    'observation_contract': {
                        'instrument': {
                            'additional_power_w': 2.0,
                            'bands': ['GP2'],
                            'exclusive_resources': ['receiver'],
                            'name': 'synthetic-receiver',
                            'provenance': {'synthetic': True},
                            'recording_streams': [
                                {
                                    'bits_per_sample': 2,
                                    'correlation_channel': {
                                        'bandwidth_hz': 400.0,
                                        'frequency_hz': 40000000000.0,
                                        'polarization': 'R',
                                        'sefd_jy': 100.0,
                                    },
                                    'group_fractions': [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                                    'representation': 'real',
                                    'sample_rate_hz': 1000.0,
                                    'streams': 1,
                                },
                            ],
                        },
                        'partial_science_allowed': False,
                        'pointing_tolerance_rad': 0.0001,
                        'roll_rad': 0.0,
                    },
                    'title': 'Учебный приёмник',
                },
            },
            'system_transmitters': {
                'radio': {
                    'additional_power_w': 2.0,
                    'capacity_source': 'Учебный цифровой поток',
                    'channel_id': 'a',
                    'group_fractions': [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    'mount': {
                        'attitude_knowledge_deg': 0.01,
                        'axis_drive': {
                            'acceleration_deg_s2': [0.08, 0.06],
                            'initial_deg': [-116.41207843527461, -0.49149543371842064],
                            'max_speed_deg_s': [0.18, 0.12],
                            'prepoint_s': 122.0,
                            'source': 'Учебные пределы двух осей в системе крепления корпуса',
                        },
                        'az_limits_deg': [-360.0, 360.0],
                        'beam_deg': 2.0,
                        'el_limits_deg': [-90.0, 90.0],
                        'ground_min_elevation_deg': 10.0,
                        'max_direction_rate_deg_s': 0.25,
                        'mount_to_body_matrix': [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                        'rate_knowledge_deg_s': 0.001,
                    },
                    'rate_bps': 2000.0,
                    'title': 'Учебный передатчик',
                },
            },
            'transition': transition,
            'wheel_momentum_limits_nms': [149.9664, 149.9664, 149.9664, 149.9664],
        },
    )
    world.component(
        spacecraft='body',
        title='КА-1',
    )
    world.component(
        receiver='receiver',
        title='Приёмник GP2, КА-1',
    )
    world.component(
        sky_source='target',
        title='Калибратор потока',
    )
    world.component(
        radio='radio',
        title='Передающая антенна, КА-1',
    )
    world.component(
        id='ground-a',
        kind='antenna',
        roles=['carrier', 'receiver'],
        title='ground-a',
    )
    world.component(
        receiver='feed-ground-a',
        title='Приёмник ground-a',
    )
    world.component(
        spacecraft='second-body',
        title='КА-2',
    )
    world.component(
        receiver='second-receiver',
        title='Приёмник GP2, КА-2',
    )
    world.component(
        radio='second-radio',
        title='Передающая антенна, КА-2',
    )
    world.component(
        sky_source='science-target',
        title='Исследуемый точечный источник',
    )
    world.connect(
        id='downlink',
        receiver_id='ground-a',
        transmitter_id='radio',
    )
    world.connect(
        id='second-link',
        receiver_id='ground-a',
        transmitter_id='second-radio',
    )
    world.settings(
        constraints=[
            world.precedence(before='record-signal', after='deliver-recording'),
            world.precedence(before='record-signal', after='deliver-second'),
            world.precedence(before='record-signal-2', after='deliver-recording-2'),
            world.precedence(before='record-signal-2', after='deliver-second-2'),
            world.precedence(before='record-signal-3', after='deliver-recording-3'),
            world.precedence(before='record-signal-3', after='deliver-second-3'),
            world.precedence(before='record-signal', after='record-signal-2'),
            world.precedence(before='record-signal', after='record-signal-3'),
        ],
    )
    world.settings(
        joint_science={
            'config': {
                'as_of_s': 255.0,
                'data_location': 'ground',
                'delay_model': {
                    'block_s': 0.2,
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
                    'orbit_max_gap_s': 2.0,
                    'sample_s': 0.1,
                    'stations': {},
                    'tropo': False,
                },
                'efficiency': 0.9,
                'observation_ids': ['record-signal', 'record-signal-2', 'record-signal-3'],
                'participants': {
                    'second-spacecraft': {
                        'band': 'GP2',
                        'clock_std_s': 2e-13,
                        'instrument': 'receiver',
                        'log_gain_std': 0.03,
                        'orbit_std_m': 0.0001,
                        'phase_std_rad': 0.04,
                    },
                    'transmitting-spacecraft': {
                        'band': 'GP2',
                        'clock_std_s': 2e-13,
                        'instrument': 'receiver',
                        'log_gain_std': 0.03,
                        'orbit_std_m': 0.0001,
                        'phase_std_rad': 0.04,
                    },
                },
                'point_sources': {
                    'science-target': {'flux_jy': 12.0, 'role': 'science'},
                    'target': {'flux_jy': 50.0, 'role': 'calibrator'},
                },
                'processing': {
                    'correlation_latency_s': 1.0,
                    'fit_latency_s': 0.5,
                    'source': 'Учебная постоянная задержка после получения обеих записей и после корреляции',
                },
                'receiver_id': 'ground-a',
            },
            'observation': 'array_visibility',
            'science': 'array_point_flux',
        },
    )
    world.bind(
        input_ref='transmitting-spacecraft',
        objects={
            'body': 'spacecraft',
            'receiver': 'instrument:receiver',
            'target': 'source:synthetic-point',
            'radio': 'transmitter:radio',
        },
    )
    world.bind(
        input_ref='ground-network',
        objects={
            'ground-a': 'station:ground-a',
            'feed-ground-a': 'instrument:feed-ground-a',
        },
    )
    world.bind(
        input_ref='second-spacecraft',
        objects={
            'second-body': 'spacecraft',
            'second-receiver': 'instrument:receiver',
            'target': 'source:synthetic-point',
            'second-radio': 'transmitter:radio',
        },
    )
    world.bind(
        component_id='science-target',
        input_ref='transmitting-spacecraft',
        object_id='source:point-source',
    )
    world.bind(
        component_id='science-target',
        input_ref='second-spacecraft',
        object_id='source:point-source',
    )
    world.settings(
        mounts=[
            {**deepcopy(mount), 'carrier_id': 'body', 'instrument_id': 'receiver'},
            {**deepcopy(mount), 'carrier_id': 'body', 'instrument_id': 'radio'},
            {**deepcopy(mount), 'carrier_id': 'ground-a', 'instrument_id': 'feed-ground-a'},
            {
                **deepcopy(mount),
                'carrier_id': 'second-body',
                'instrument_id': 'second-receiver',
            },
            {**deepcopy(mount), 'carrier_id': 'second-body', 'instrument_id': 'second-radio'},
        ],
    )
    world.settings(
        objectives=[
            {
                'direction': 'max',
                'metric': 'scheduled_time_s',
                'name': 'exposure',
                'source': 'planning',
                'unit': 's',
            },
            {
                'direction': 'min',
                'metric': 'max_flux_std_jy',
                'name': 'precision',
                'source': 'science',
                'unit': 'Jy',
            },
        ],
    )
    world.observe_series(
        exposure=2.0 * u.s,
        instrument_ids=['receiver', 'second-receiver'],
        requests=[
            {'id': 'record-signal', 'target_id': 'target'},
            {'id': 'record-signal-2', 'target_id': 'science-target'},
            {'id': 'record-signal-3', 'target_id': 'science-target'},
        ],
    )
    world.settings(
        optimization={
            'engine': 'nsga',
            'mode': 'pareto',
            'parameters': {'generations': 1, 'population': 4},
            'repair_limit': 0,
            'variables': [
                {
                    'bounds': [200.0, 400.0],
                    'kind': 'parameter',
                    'name': 'correlation_bandwidth_hz',
                    'step': 200.0,
                    'targets': [
                        {
                            'input_ref': 'transmitting-spacecraft',
                            'path': [
                                'scenario',
                                'config',
                                'system_instruments',
                                'receiver',
                                'observation_contract',
                                'instrument',
                                'recording_streams',
                                0,
                                'correlation_channel',
                                'bandwidth_hz',
                            ],
                        },
                        {
                            'input_ref': 'second-spacecraft',
                            'path': [
                                'scenario',
                                'config',
                                'system_instruments',
                                'receiver',
                                'observation_contract',
                                'instrument',
                                'recording_streams',
                                0,
                                'correlation_channel',
                                'bandwidth_hz',
                            ],
                        },
                    ],
                },
            ],
        },
    )
    world.settings(
        planning={
            'iterations': 40,
            'max_checks': 6,
            'max_grid_cells': 20000,
            'repair_steps': 35,
            'restarts': 2,
        },
    )
    world.transfer_series(
        deadline_s=255.0,
        duration_s=2.0,
        requests=[
            {
                'connection_id': 'downlink',
                'id': 'deliver-recording',
                'instrument_ids': ['receiver'],
                'observation_ids': ['record-signal'],
            },
            {
                'connection_id': 'second-link',
                'id': 'deliver-second',
                'instrument_ids': ['second-receiver'],
                'observation_ids': ['record-signal'],
            },
            {
                'connection_id': 'downlink',
                'id': 'deliver-recording-2',
                'instrument_ids': ['receiver'],
                'observation_ids': ['record-signal-2'],
            },
            {
                'connection_id': 'second-link',
                'id': 'deliver-second-2',
                'instrument_ids': ['second-receiver'],
                'observation_ids': ['record-signal-2'],
            },
            {
                'connection_id': 'downlink',
                'id': 'deliver-recording-3',
                'instrument_ids': ['receiver'],
                'observation_ids': ['record-signal-3'],
            },
            {
                'connection_id': 'second-link',
                'id': 'deliver-second-3',
                'instrument_ids': ['second-receiver'],
                'observation_ids': ['record-signal-3'],
            },
        ],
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
        'calibrations': {
            'transport': {
                'registry': {
                    'configuration_id': 'joint-example',
                    'registry_id': 'transport',
                    'revision': 1,
                    'schema_version': 'parameter-registry-1.0',
                },
                'defaults': {
                    'confirmation_ref': None,
                    'coverage': ['joint-example'],
                    'label': 'Заданный срок транспорта',
                    'quantity': 'time',
                    'retrieval_date': '2026-01-01',
                    'source_kind': 'synthetic',
                    'source_url_or_ref': 'declared_in_this_example',
                    'unit': 's',
                },
                'parameters': {'latency': {}},
            },
        },
        'precedence': {
            'record-signal': {
                'deliver-recording': {'kind': 'hard', 'name': 'record-signal-before-deliver-recording'},
                'deliver-second': {'kind': 'hard', 'name': 'record-signal-before-deliver-second'},
                'record-signal-2': {'kind': 'hard', 'name': 'calibrate-before-record-signal-2'},
                'record-signal-3': {'kind': 'hard', 'name': 'calibrate-before-record-signal-3'},
            },
            'record-signal-2': {
                'deliver-recording-2': {'kind': 'hard', 'name': 'record-signal-2-before-deliver-recording-2'},
                'deliver-second-2': {'kind': 'hard', 'name': 'record-signal-2-before-deliver-second-2'},
            },
            'record-signal-3': {
                'deliver-recording-3': {'kind': 'hard', 'name': 'record-signal-3-before-deliver-recording-3'},
                'deliver-second-3': {'kind': 'hard', 'name': 'record-signal-3-before-deliver-second-3'},
            },
        },
        'model_headers': {
            'transmitting-spacecraft': {
                'scenario': {
                    'name': 'spacecraft-demo',
                    'goal_reference_fields': {
                        'batch_anchor_goal_id': 'one',
                        'calibrates_goal_id': 'one',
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
                'profile': {'name': 'spacecraft'},
                'collection': {'name': 'no-observation-program'},
                'configuration': {
                    'registry_binding': {
                        'demonstration': True,
                        'product_name': 'parameter-passport',
                        'registry_hash': 'e69de7cc01380d34acaafebafb437fa24c645a8379308b9116dd87cd876e0bd5',
                        'rows': [
                            {
                                'parameter_id': 'latency',
                                'reason': 'Нет тождественного числового входа этой модели',
                                'status': 'not_bound',
                            },
                        ],
                        'source_intent_fingerprint': '3c69b4ed7429adc3',
                        'validity_scope': 'structural',
                    },
                },
            },
            'ground-network': {
                'scenario': {'name': 'ground-conditions', 'goal_reference_fields': {}},
                'profile': {'name': 'ground'},
                'collection': {'name': 'empty'},
            },
            'second-spacecraft': {
                'scenario': {
                    'name': 'spacecraft-demo',
                    'goal_reference_fields': {
                        'batch_anchor_goal_id': 'one',
                        'calibrates_goal_id': 'one',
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
                'profile': {'name': 'spacecraft'},
                'collection': {'name': 'no-observation-program'},
                'configuration': {
                    'registry_binding': {
                        'demonstration': True,
                        'product_name': 'parameter-passport',
                        'registry_hash': 'e69de7cc01380d34acaafebafb437fa24c645a8379308b9116dd87cd876e0bd5',
                        'rows': [
                            {
                                'parameter_id': 'latency',
                                'reason': 'Нет тождественного числового входа этой модели',
                                'status': 'not_bound',
                            },
                        ],
                        'source_intent_fingerprint': '3c69b4ed7429adc3',
                        'validity_scope': 'structural',
                    },
                },
            },
        },
    }


if __name__ == "__main__":
    world = make_world()
