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
# Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
# Оба источника имеют заданные синтетические потоки. Разные направления
# требуют проверки фактического манёвра SOAP между экспозициями.
# Источник определяет направление. Смонтированный прибор задаёт единую
# схему записи и допуск наведения для всех экспозиций программы мира.
# Начальное состояние и связь с общим OFF задаются до расчёта.
# Поворот от OFF к ON рассчитывает SOAP из фактического состояния.
# После первой разгрузки давление света и гравитационный момент
# продолжают менять момент маховиков между наблюдениями.
# Начальное состояние из soap_configuration — покой. Измеряем накопление
# при разгоне, торможении и удержании под внешними моментами в самом опыте.
# Снять общий OFF первым, затем один раз навестись на источник.
# Две научные экспозиции разделены разгрузкой и восстановлением наведения.
# Очерёдность нужна для измерения влияния разгрузки между двумя ON.
# Смежность уже задана dump_and_stabilize.
# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
# Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.
# Синтетическая чувствительность, постоянный поток и отклик каналов.
# Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.
#
# seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
# последующем вызове планирования или моделирования, а не этой фабрикой.
# Составить наблюдения ON и OFF на одном телескопе по указанным экспозициям.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('radiometer-world', inputs=world_inputs())
    world.settings(
        system_id='Одиночный телескоп',
        epoch_utc='2014-08-23T08:29:43.000Z',
        horizon_s=474.0,
    )
    parameters_defaults = {'max_thrust_n': 2.0, 'propellant_mass_kg': 2.0}
    recording_streams = [
        {
            'band': 'GP3',
            'bits_per_sample': 2,
            'group_fractions': [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            'representation': 'real',
            'sample_rate_hz': 2000000.0,
            'streams': 1,
        },
    ]
    target_quaternion_wxyz = [0.9175578338658449, -0.07527136132759028, 0.20974428331627962, 0.3292858625745269]
    world.model(
        name='spacecraft-demo',
        kind='spacecraft',
        time_quantum_s=1.0,
        frame='ICRF',
        time_scale='UTC',
        sandbox=True,
        engines={
            'outer': 'nsga',
            'scheduler': 'gds',
            'twin': 'soap',
            'observation': 'radiometer_observation',
            'science': 'radiometer_gls',
        },
        seed=42,
        config={
            'constraints': [
                world.precedence(before='unload-1:dump', after='unload-1:stabilize', minimum_gap=0.0 * u.s, maximum_gap=0.0 * u.s),
                world.precedence(before='unload-2:dump', after='unload-2:stabilize', minimum_gap=0.0 * u.s, maximum_gap=0.0 * u.s),
                world.precedence(before='point-2', after='point-0'),
                world.precedence(before='point-0', after='unload-1:dump'),
                world.precedence(before='unload-1:stabilize', after='point-1'),
                world.precedence(before='point-1', after='unload-2:dump'),
            ],
            'description': 'SOAP integration sandbox; не flight acceptance и не годовая программа',
            'eop': {'dut1_s': 0.0, 'xp_rad': 0.0, 'yp_rad': 0.0},
            'gds': {'iterations': 30, 'repair_steps': 20, 'restarts': 1},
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
            'planning_metrics': {'action_kinds': ['point']},
            'receiver_bands': {
                'GP2': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [33.0, 50.0]},
                'GP3': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [84.0, 116.0]},
                'GP4': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [211.0, 275.0]},
                'GP5': {'max_bandwidth_hz': 4000000000.0, 'rf_range_ghz': [300.0, 373.0]},
            },
            'resources': {
                'base_power_w': [{'end_s': 474.0, 'start_s': 0.0, 'value': 700.0}],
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
                'initial_propellant_kg': 24.0,
                'integration_step_s': 5.0,
                'propellant_reserve_kg': 1.0,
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
                'radiometer': {
                    'data_location': 'acquired',
                    'line_spectrum': {
                        'amplitude_parameter': 'amplitude',
                        'band': 'GP3',
                        'center_parameter': 'center',
                        'edges_hz': world.frequency_edges(first=99999500000.0 * u.Hz, spacing=31250.0 * u.Hz, count=33),
                        'fit': {
                            'flux_scale_jy': 10.0,
                            'initial_center_hz': 100000000000.0,
                            'initial_sigma_hz': 120000.0,
                            'sigma_bounds_hz': [20000.0, 350000.0],
                        },
                        'frequency_frame': 'receiver',
                        'response': world.channel_response(channels=32, weights=[0.25, 0.5, 0.25]),
                        'sigma_parameter': 'sigma',
                        'slope_parameters': {
                            'reference-direction': 'reference_slope',
                            'synthetic-point': 'source_slope',
                        },
                        'target_id': 'synthetic-point',
                    },
                    'measurement_assumptions': 'unresolved_gaussian_line; linear_continuum; rectangular_channels; independent_thermal_noise',
                    'noise': {
                        'source_ref': 'declared-independent-thermal-noise',
                        'type': 'independent',
                    },
                    'on_off_pairs': [
                        {'band': 'GP3', 'off_goal': 'point-2', 'on_goal': 'point-0'},
                        {'band': 'GP3', 'off_goal': 'point-2', 'on_goal': 'point-1'},
                    ],
                    'parameter_registry': world.calibration(
                        name='tutorial-radiometer',
                        status='not_calibrated',
                        fidelity='parameter_only',
                        scope='structural',
                        values={
                            'sefd': 1000.0 * u.Jy,
                            'bandwidth': 1000000.0 * u.Hz,
                            'polarizations': 1,
                            'efficiency': 1.0,
                            'flux': 5.0 * u.Jy,
                            'reference_flux': 2.0 * u.Jy,
                            'amplitude': 40.0 * u.Jy,
                            'center': 100000062500.0 * u.Hz,
                            'sigma': 75000.0 * u.Hz,
                            'source_slope': 2.0 * u.Jy,
                            'reference_slope': -1.0 * u.Jy,
                        },
                        assumptions=['Учебная постоянная характеристика, не измерение аппаратуры'],
                    ),
                    'rank_rtol': 1e-12,
                    'receivers': {
                        'GP3': {
                            'bandwidth': 'bandwidth',
                            'efficiency': 'efficiency',
                            'polarizations': 'polarizations',
                            'sefd': 'sefd',
                        },
                    },
                    'sources': [
                        {
                            'band': 'GP3',
                            'flux_parameter': 'flux',
                            'target_id': 'synthetic-point',
                        },
                        {
                            'band': 'GP3',
                            'flux_parameter': 'reference_flux',
                            'target_id': 'reference-direction',
                        },
                    ],
                },
            },
            'soap_payload': {
                'attitude_modes': {},
                'control_systems': {
                    'control_order': {'first': 'r', 'second': '0'},
                    'pulse_engines': {
                        'count': 12,
                        'parameters': [
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, -2000.0, 0.0],
                                'position': [0.0, 0.0, -1.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 2000.0, 0.0],
                                'position': [0.0, 0.0, -1.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, -2000.0, 0.0],
                                'position': [0.0, 0.0, 1.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 2000.0, 0.0],
                                'position': [0.0, 0.0, 1.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 0.0, -2000.0],
                                'position': [-1.0, 0.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 0.0, 2000.0],
                                'position': [-1.0, 0.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 0.0, -2000.0],
                                'position': [1.0, 0.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [0.0, 0.0, 2000.0],
                                'position': [1.0, 0.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [-2000.0, 0.0, 0.0],
                                'position': [0.0, -1.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [2000.0, 0.0, 0.0],
                                'position': [0.0, -1.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [-2000.0, 0.0, 0.0],
                                'position': [0.0, 1.0, 0.0],
                            },
                            {
                                **parameters_defaults,
                                'effective_exhaust_velocity_body_m_s': [2000.0, 0.0, 0.0],
                                'position': [0.0, 1.0, 0.0],
                            },
                        ],
                    },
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
                    'interval': 474.0,
                    'output_step': 1.0,
                    'start_time': '2014-08-23T08:29:43.000',
                    'step': 0.25,
                },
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
            'soap_timeout_s': 15.0,
            'sources': [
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
                    'source_id': 'reference-direction',
                    'urgency': 0.0,
                },
            ],
            'system_instruments': {
                'radiometer': {
                    'mount': {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]},
                    'observation_contract': {
                        'instrument': {
                            'additional_power_w': 0.0,
                            'bands': ['GP3'],
                            'exclusive_resources': ['radiometer'],
                            'name': 'GP3',
                            'provenance': {'source': 'tutorial'},
                            'recording_streams': deepcopy(recording_streams),
                        },
                        'partial_science_allowed': False,
                        'pointing_tolerance_rad': 0.0001,
                        'roll_rad': 0.0,
                    },
                    'title': 'Спектральный радиометр GP3',
                },
            },
            'system_support_goal_ids': ['unload-1:dump', 'unload-1:stabilize', 'unload-2:dump', 'unload-2:stabilize'],
            'transition': {
                'angular_rate_tolerance_rad_s': 1e-05,
                'idle_hold_parameters': {'additional_power_w': 0.0},
                'max_native_evaluations': 36,
                'routine_parameters': {'additional_power_w': 0.0},
            },
            'wheel_momentum_limits_nms': [149.9664, 149.9664, 149.9664, 149.9664],
        },
    )
    world.goal_series(
        kind='point',
        exposure=4.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'bands': ['GP3'],
            'partial_science_allowed': False,
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': True,
            'recording_streams': deepcopy(recording_streams),
            'scientific_value': 1.0,
            'soap': {'kind': 'stop'},
            'urgency': 0.0,
        },
        goals=[
            {
                'name': 'point-0',
                'target_id': 'synthetic-point',
                'parameters': {'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz)},
            },
            {
                'name': 'point-1',
                'target_id': 'synthetic-point',
                'parameters': {'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz)},
            },
            {
                'name': 'point-2',
                'target_id': 'reference-direction',
                'parameters': {
                    'target_quaternion_wxyz': [
                        0.9168372605005372,
                        -0.07572877287349274,
                        0.20957956765639965,
                        0.3312868780043996,
                    ],
                },
            },
        ],
    )
    world.goal(
        name='unload-1:dump',
        target_id='spacecraft',
        kind='momentum_dump',
        exposure=20.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'additional_power_w': 0.0,
            'delta_v_measure': 'total',
            'max_residual_wheel_momentum_nms': [1e-06, 1e-06, 1e-06, 1e-06],
            'produces_observations': False,
            'soap': {'kind': 'dump'},
            'stabilization_goal_id': 'unload-1:stabilize',
            'stabilization_policy': {'offset_s': 70.0, 'slope_s_per_mm_s': 14.0},
        },
    )
    world.goal(
        name='unload-1:stabilize',
        target_id='spacecraft',
        kind='stabilize_after_dump',
        exposure=100.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'additional_power_w': 0.0,
            'delta_v_measure': 'total',
            'dump_goal_id': 'unload-1:dump',
            'max_angular_rate_rad_s': 1e-07,
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': False,
            'requires_pointing': True,
            'soap': {'kind': 'stop'},
            'stabilization_policy': {'offset_s': 70.0, 'slope_s_per_mm_s': 14.0},
            'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz),
        },
    )
    world.goal(
        name='unload-2:dump',
        target_id='spacecraft',
        kind='momentum_dump',
        exposure=20.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'additional_power_w': 0.0,
            'delta_v_measure': 'total',
            'max_residual_wheel_momentum_nms': [1e-06, 1e-06, 1e-06, 1e-06],
            'produces_observations': False,
            'soap': {'kind': 'dump'},
            'stabilization_goal_id': 'unload-2:stabilize',
            'stabilization_policy': {'offset_s': 70.0, 'slope_s_per_mm_s': 14.0},
        },
    )
    world.goal(
        name='unload-2:stabilize',
        target_id='spacecraft',
        kind='stabilize_after_dump',
        exposure=100.0 * u.s,
        resources=['spacecraft'],
        priority=1.0,
        optional=False,
        parameters={
            'additional_power_w': 0.0,
            'delta_v_measure': 'total',
            'dump_goal_id': 'unload-2:dump',
            'max_angular_rate_rad_s': 1e-07,
            'pointing_tolerance_rad': 0.0001,
            'produces_observations': False,
            'requires_pointing': True,
            'soap': {'kind': 'stop'},
            'stabilization_policy': {'offset_s': 70.0, 'slope_s_per_mm_s': 14.0},
            'target_quaternion_wxyz': deepcopy(target_quaternion_wxyz),
        },
    )
    world.place()
    world.place(
        instrument='radiometer',
        on='spacecraft',
    )
    world.place(source='synthetic-point')
    world.place(source='reference-direction')
    world.observe_goals(
        goals=['point-0', 'point-1', 'point-2'],
        instrument_ids=['radiometer'],
    )
    return world


def world_inputs():
    return {
        'calibrations': {
            'tutorial-radiometer': {
                'registry': {
                    'configuration_id': 'tutorial-radiometer',
                    'registry_id': 'tutorial-radiometer',
                    'revision': 1,
                    'schema_version': 'parameter-registry-1.0',
                },
                'defaults': {
                    'confirmation_ref': None,
                    'coverage': ['tutorial-radiometer'],
                    'retrieval_date': '2026-11-22',
                    'source_kind': 'synthetic',
                    'source_url_or_ref': 'declared-radiometer-example',
                },
                'parameters': {
                    'sefd': {'label': 'sefd', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'bandwidth': {'label': 'bandwidth', 'quantity': 'frequency', 'unit': 'Hz'},
                    'polarizations': {'label': 'polarizations', 'quantity': 'count', 'unit': '1'},
                    'efficiency': {'label': 'efficiency', 'quantity': 'dimensionless', 'unit': '1'},
                    'flux': {'label': 'flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_flux': {'label': 'reference_flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'amplitude': {'label': 'amplitude', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'center': {'label': 'center', 'quantity': 'frequency', 'unit': 'Hz'},
                    'sigma': {'label': 'sigma', 'quantity': 'frequency', 'unit': 'Hz'},
                    'source_slope': {'label': 'source_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_slope': {'label': 'reference_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                },
            },
        },
        'precedence': {
            'unload-1:dump': {'unload-1:stabilize': {'approval_state': 'draft', 'kind': 'hard', 'name': 'unload-1:adjacent'}},
            'unload-2:dump': {'unload-2:stabilize': {'approval_state': 'draft', 'kind': 'hard', 'name': 'unload-2:adjacent'}},
            'point-2': {'point-0': {'kind': 'hard', 'name': 'point-2-before-point-0'}},
            'point-0': {'unload-1:dump': {'kind': 'hard', 'name': 'point-0-before-unload-1:dump'}},
            'unload-1:stabilize': {'point-1': {'kind': 'hard', 'name': 'unload-1:stabilize-before-point-1'}},
            'point-1': {'unload-2:dump': {'kind': 'hard', 'name': 'point-1-before-unload-2:dump'}},
        },
        'model_headers': {
            'spacecraft-demo': {
                'model': {
                    'provenance': {
                        'instrument_inputs': 'receiver-frame line and linear continua, synthetic thermal noise',
                        'production_configuration': False,
                        'purpose': 'radiometer_api_example',
                    },
                },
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
                'collection': {'name': 'spacecraft-demo-goals'},
                'configuration': {'radiometer': 'single-dish-radiometry-1.0'},
            },
        },
    }


if __name__ == "__main__":
    world = make_world()
