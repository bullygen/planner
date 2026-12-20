# RA и Dec в радианах из строк снимка IERS. Это направления фазовых центров;
# поток, структура квазаров и чувствительность антенн из координат не выводятся.
# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
# EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
# Координаты трёх станций и четырёх источников каталожные. Часы и механика приводов учебные.
# Для семейства задаются порядок источников, доля горизонта на один скан (с),
# время успокоения привода (с) и число сканов. В OOD добавлены длинные сеансы.
# Мир конструктора — ещё один самостоятельный сеанс для проверки предложения
# и заказа графиков. Он не участвует в настройке весов или в выборе порога.
# Отдельная команда L1 в IDE. Один вариант заново обучает сеть и проверяет контрольный сеанс.
# Проверим промежуточный бюджет рядом с лучшим по неопределённости UT1.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.
# Подготовить физический вход без вычисления расписания или задержек.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('network-world', inputs={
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
        'model_headers': {
            'earth-rotation-session': {
                'model': {
                    'provenance': {
                        'catalogue_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                        'correlation_latency': 'unknown',
                        'drive_and_noise': 'synthetic',
                        'eop_sha256': '632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                        'observables': 'simulated network delays',
                    },
                },
                'scenario': {'name': 'ground-network', 'goal_reference_fields': {}},
                'profile': {'name': 'network-eop'},
                'collection': {'name': 'geodetic-scans'},
                'configuration': {
                    'direction/["ICRF J073918.0+013704", "ICRF", 2.0040767788116987, 0.028238543724819244, "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt", 1408]': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'direction/["ICRF J083740.2+245423", "ICRF", 2.2587648073186926, 0.4346990798070876, "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt", 1620]': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'direction/["ICRF J092833.4-040908", "ICRF", 2.4808014991597886, -0.07247405585949512, "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt", 1792]': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'direction/["ICRF J094635.0+101706", "ICRF", 2.559457713550112, 0.1795077653986414, "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt", 1849]': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                },
            },
        },
    })
    world.settings(
        system_id='Наземный интерферометр',
        epoch_utc='2014-04-23T13:00:00Z',
        horizon_s=640.0,
    )
    stations_defaults = {
        'available': True,
        'az_acceleration_deg_s2': 5.0,
        'az_limits_deg': [-180.0, 540.0],
        'clock_noise': {'integrated_walk_s2_per_s3': 1e-33, 'random_walk_s2_per_s': 1e-26},
        'el_acceleration_deg_s2': 5.0,
        'el_limits_deg': [5.0, 90.0],
        'initial_state': {'az_deg': 180.0, 'el_deg': 45.0},
        'min_elevation_deg': 10.0,
        'settle_s': 2.0,
        'wet_turbulence': {
            'cn_m_minus_one_third': 1e-07,
            'height_m': 1000.0,
            'quadrature_order': 16,
            'wind_enu_m_s': [5.0, 0.0, 0.0],
        },
    }
    mount = {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]}
    observation_contract = {'available': True, 'exclusive_resources': ['front-end'], 'unavailable': []}
    world.model(
        name='earth-rotation-session',
        kind='antennaarray',
        time_quantum_s=5.0,
        frame='ICRF',
        time_scale='UTC',
        sandbox=True,
        engines={
            'outer': 'nsga',
            'scheduler': 'gds',
            'twin': 'antenna',
            'observation': 'eop',
            'science': 'fisher',
        },
        seed=42,
        config={
            'constraints': [],
            'data_latency': {'status': 'not_modeled'},
            'eop': {
                'dut1_s': -0.2348364249999958,
                'xp_rad': 3.206410222696946e-07,
                'yp_rad': 2.1316409134444294e-06,
            },
            'gds': {'iterations': 300, 'repair_steps': 80, 'restarts': 2, 'seed': 42},
            'geometry_step_s': 5.0,
            'minimum_stations_per_science_scan': 3,
            'objectives': [
                {
                    'direction': 'min',
                    'metric': 'sigma_ut1_s',
                    'name': 'ut1_uncertainty',
                    'source': 'science',
                    'unit': 's',
                },
            ],
            'observation_unit': 'network_scan',
            'planning_metrics': {'action_kinds': ['science_scan']},
            'sample_axis_rates': True,
            'scan_duration_range_s': [20.0, 30.0],
            'science': {
                'delay_model': {
                    'block_s': 30.0,
                    'degree': 5,
                    'derivative_steps': {'ut1_s': 0.1, 'xp_rad': 1e-07, 'yp_rad': 1e-07},
                    'engine': 'ariadna',
                    'file_refs': {
                        'VLBI_atmload4_12.cat': world.input_file('VLBI_atmload4_12.cat'),
                        'VLBI_ocload_40.cat': world.input_file('VLBI_ocload_40.cat'),
                        'antenna-info.cat': world.input_file('antenna-info.cat'),
                        'eop': world.input_file('eop'),
                        'ephemeris': world.input_file('ephemeris'),
                    },
                    'sample_s': 6.0,
                    'stations': {
                        'BADARY': {
                            'axis_offset_m': -0.004,
                            'coordinate_epoch_mjd': 54466.0,
                            'mount': 'AZEL',
                            'name': 'BADARY',
                            'velocity_m_per_year': [-0.02696, -0.00142, -0.0035],
                        },
                        'HART15M': {
                            'axis_offset_m': 1.495,
                            'coordinate_epoch_mjd': 55197.0,
                            'mount': 'AZEL',
                            'name': 'HART15M',
                            'velocity_m_per_year': [-0.0011, 0.0193, 0.0163],
                        },
                        'KALYAZIN': {
                            'axis_offset_m': 0.0,
                            'coordinate_epoch_mjd': 51544.5,
                            'mount': 'AZEL',
                            'name': 'KALYAZIN',
                            'velocity_m_per_year': [0.0, 0.0, 0.0],
                        },
                    },
                },
                'delay_sigma_ps': 20.0,
                'parameter_scales': [1e-08, 1e-08, 0.0001, 1e-10, 1e-10, 1e-13, 1e-13, 0.01, 0.01, 0.01],
                'prior_covariance_scaled': [
                    [10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                ],
                'true_parameter_offsets': [2e-09, -3e-09, 5e-05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            },
            'sources': [
                {
                    'dec_rad': 0.028238543724819244,
                    'enabled': True,
                    'frame': 'ICRF',
                    'name': '0736+017',
                    'provenance': {
                        'line': 1408,
                        'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                    },
                    'ra_rad': 2.0040767788116987,
                    'source_id': 'ICRF J073918.0+013704',
                },
                {
                    'dec_rad': 0.4346990798070876,
                    'enabled': True,
                    'frame': 'ICRF',
                    'name': '0834+250',
                    'provenance': {
                        'line': 1620,
                        'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                    },
                    'ra_rad': 2.2587648073186926,
                    'source_id': 'ICRF J083740.2+245423',
                },
                {
                    'dec_rad': -0.07247405585949512,
                    'enabled': True,
                    'frame': 'ICRF',
                    'name': '0926-039',
                    'provenance': {
                        'line': 1792,
                        'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                    },
                    'ra_rad': 2.4808014991597886,
                    'source_id': 'ICRF J092833.4-040908',
                },
                {
                    'dec_rad': 0.1795077653986414,
                    'enabled': True,
                    'frame': 'ICRF',
                    'name': '0943+105',
                    'provenance': {
                        'line': 1849,
                        'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                    },
                    'ra_rad': 2.559457713550112,
                    'source_id': 'ICRF J094635.0+101706',
                },
            ],
            'stations': [
                {
                    **stations_defaults,
                    'ecef_m': [-838200.9324, 3865751.5664, 4987670.908],
                    'max_az_speed_deg_s': 10.0,
                    'max_el_speed_deg_s': 10.0,
                    'name': 'BADARY',
                    'station_id': 'BADARY',
                },
                {
                    **stations_defaults,
                    'ecef_m': [2731190.445, 2126198.279, 5339535.645],
                    'max_az_speed_deg_s': 10.0,
                    'max_el_speed_deg_s': 10.0,
                    'name': 'KALYAZIN',
                    'station_id': 'KALYAZIN',
                },
                {
                    **stations_defaults,
                    'ecef_m': [5085490.8006, 2668161.4281, -2768692.6691],
                    'max_az_speed_deg_s': 2.0,
                    'max_el_speed_deg_s': 1.0,
                    'name': 'HART15M',
                    'station_id': 'HART15M',
                },
            ],
            'system_instruments': {
                'feed-BADARY': {
                    'carrier_id': 'BADARY',
                    'measurement_model': None,
                    'mount': deepcopy(mount),
                    'observation_contract': observation_contract,
                    'title': 'Приёмник BADARY',
                },
                'feed-HART15M': {
                    'carrier_id': 'HART15M',
                    'measurement_model': None,
                    'mount': deepcopy(mount),
                    'observation_contract': observation_contract,
                    'title': 'Приёмник HART15M',
                },
                'feed-KALYAZIN': {
                    'carrier_id': 'KALYAZIN',
                    'measurement_model': None,
                    'mount': deepcopy(mount),
                    'observation_contract': observation_contract,
                    'title': 'Приёмник KALYAZIN',
                },
            },
            'target_observations_per_day': 1400,
        },
    )
    world.goal_series(
        kind='science_scan',
        exposure=25.0 * u.s,
        resources=['BADARY', 'KALYAZIN', 'HART15M'],
        priority=1.0,
        optional=False,
        parameters={'instrument_ids': ['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M']},
        goals=[
            {'name': 'scan-1', 'target_id': 'ICRF J073918.0+013704'},
            {'name': 'scan-2', 'target_id': 'ICRF J083740.2+245423'},
            {'name': 'scan-3', 'target_id': 'ICRF J094635.0+101706'},
            {'name': 'scan-4', 'target_id': 'ICRF J092833.4-040908'},
        ],
    )
    world.place(station='BADARY')
    world.place(instrument='feed-BADARY')
    world.place(station='KALYAZIN')
    world.place(instrument='feed-KALYAZIN')
    world.place(station='HART15M')
    world.place(instrument='feed-HART15M')
    world.place(source='ICRF J073918.0+013704')
    world.place(source='ICRF J083740.2+245423')
    world.place(source='ICRF J092833.4-040908')
    world.place(source='ICRF J094635.0+101706')
    world.observe_goals(
        goals=['scan-1', 'scan-2', 'scan-3', 'scan-4'],
        instrument_ids=['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M'],
    )
    common_experiment_intent = {
        **world.defaults('ExperimentIntent'),
        'name': 'earth-rotation-session',
        'provenance': {
            'catalogue_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
            'correlation_latency': 'unknown',
            'drive_and_noise': 'synthetic',
            'eop_sha256': '632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
            'observables': 'simulated network delays',
        },
        'seed': 42,
    }
    common_goals = {**world.defaults('Goals'), 'name': 'geodetic-scans'}
    common_observation_goal = {
        **world.defaults('ObservationGoal'),
        'duration_s': 25.0,
        'kind': 'science_scan',
        'optional': False,
        'parameters': {'instrument_ids': ['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M']},
        'priority': 1.0,
        'resources': ['BADARY', 'KALYAZIN', 'HART15M'],
    }
    common_scenario_snapshot = {
        **world.defaults('ScenarioSnapshot'),
        'epoch_utc': '2014-04-23T13:00:00Z',
        'frame': 'ICRF',
        'name': 'ground-network',
        'profile': {
            **world.defaults('EngineProfile'),
            'config': {},
            'name': 'network-eop',
            'observation': 'eop',
            'outer': 'nsga',
            'scheduler': 'gds',
            'science': 'fisher',
            'twin': 'antenna',
        },
        'sandbox': True,
        'scenario': 'antennaarray',
        'seed': 42,
        'time_quantum_s': 5.0,
        'time_scale': 'UTC',
    }
    common_config = {
        'constraints': [],
        'data_latency': {'status': 'not_modeled'},
        'eop': {'dut1_s': -0.2348364249999958, 'xp_rad': 3.206410222696946e-07, 'yp_rad': 2.1316409134444294e-06},
        'gds': {'iterations': 300, 'repair_steps': 80, 'restarts': 2, 'seed': 42},
        'geometry_step_s': 5.0,
        'minimum_stations_per_science_scan': 3,
        'objectives': [
            {
                'direction': 'min',
                'metric': 'sigma_ut1_s',
                'name': 'ut1_uncertainty',
                'source': 'science',
                'unit': 's',
            },
        ],
        'observation_unit': 'network_scan',
        'planning_metrics': {'action_kinds': ['science_scan']},
        'sample_axis_rates': True,
        'scan_duration_range_s': [20.0, 30.0],
        'science': {
            'delay_model': {
                'block_s': 30.0,
                'degree': 5,
                'derivative_steps': {'ut1_s': 0.1, 'xp_rad': 1e-07, 'yp_rad': 1e-07},
                'engine': 'ariadna',
                'file_refs': {
                    'VLBI_atmload4_12.cat': {
                        **world.defaults('ArtifactRef'),
                        'media_type': 'text/plain',
                        'name': 'project-input-3633d160e1a7f103',
                        'relative_path': 'objects/sha256/36/3633d160e1a7f10330bd61d60f2b61043bdc64fb28476d38b5f5f52c36ec71a2',
                        'role': 'project-input',
                        'sha256': '3633d160e1a7f10330bd61d60f2b61043bdc64fb28476d38b5f5f52c36ec71a2',
                        'size_bytes': 39451,
                    },
                    'VLBI_ocload_40.cat': {
                        **world.defaults('ArtifactRef'),
                        'media_type': 'text/plain',
                        'name': 'project-input-df1b787eef346556',
                        'relative_path': 'objects/sha256/df/df1b787eef346556ec5e28e5b42f0aea3c828e512ea64e3e114e7eb7bc4c4405',
                        'role': 'project-input',
                        'sha256': 'df1b787eef346556ec5e28e5b42f0aea3c828e512ea64e3e114e7eb7bc4c4405',
                        'size_bytes': 137510,
                    },
                    'antenna-info.cat': {
                        **world.defaults('ArtifactRef'),
                        'media_type': 'text/plain',
                        'name': 'project-input-e4c1fce023cdb689',
                        'relative_path': 'objects/sha256/e4/e4c1fce023cdb689761e2aa60f7ba3e42da082094320f3e89b50a1ef7f472fb5',
                        'role': 'project-input',
                        'sha256': 'e4c1fce023cdb689761e2aa60f7ba3e42da082094320f3e89b50a1ef7f472fb5',
                        'size_bytes': 85979,
                    },
                    'eop': {
                        **world.defaults('ArtifactRef'),
                        'media_type': 'text/plain',
                        'name': 'project-input-632cbf01c825c74e',
                        'relative_path': 'objects/sha256/63/632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                        'role': 'project-input',
                        'sha256': '632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                        'size_bytes': 3478920,
                    },
                    'ephemeris': {
                        **world.defaults('ArtifactRef'),
                        'media_type': 'application/octet-stream',
                        'name': 'project-input-ddd474135f5322c1',
                        'relative_path': 'objects/sha256/dd/ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b',
                        'role': 'project-input',
                        'sha256': 'ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b',
                        'size_bytes': 112720608,
                    },
                },
                'sample_s': 6.0,
                'stations': {
                    'BADARY': {
                        'axis_offset_m': -0.004,
                        'coordinate_epoch_mjd': 54466.0,
                        'mount': 'AZEL',
                        'name': 'BADARY',
                        'velocity_m_per_year': [-0.02696, -0.00142, -0.0035],
                    },
                    'HART15M': {
                        'axis_offset_m': 1.495,
                        'coordinate_epoch_mjd': 55197.0,
                        'mount': 'AZEL',
                        'name': 'HART15M',
                        'velocity_m_per_year': [-0.0011, 0.0193, 0.0163],
                    },
                    'KALYAZIN': {
                        'axis_offset_m': 0.0,
                        'coordinate_epoch_mjd': 51544.5,
                        'mount': 'AZEL',
                        'name': 'KALYAZIN',
                        'velocity_m_per_year': [0.0, 0.0, 0.0],
                    },
                },
            },
            'delay_sigma_ps': 20.0,
            'parameter_scales': [1e-08, 1e-08, 0.0001, 1e-10, 1e-10, 1e-13, 1e-13, 0.01, 0.01, 0.01],
            'prior_covariance_scaled': [
                [10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            ],
            'true_parameter_offsets': [2e-09, -3e-09, 5e-05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        },
        'sources': [
            {
                'dec_rad': 0.028238543724819244,
                'enabled': True,
                'frame': 'ICRF',
                'name': '0736+017',
                'provenance': {
                    'line': 1408,
                    'source_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                },
                'ra_rad': 2.0040767788116987,
                'source_id': 'ICRF J073918.0+013704',
            },
            {
                'dec_rad': 0.4346990798070876,
                'enabled': True,
                'frame': 'ICRF',
                'name': '0834+250',
                'provenance': {
                    'line': 1620,
                    'source_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                },
                'ra_rad': 2.2587648073186926,
                'source_id': 'ICRF J083740.2+245423',
            },
            {
                'dec_rad': -0.07247405585949512,
                'enabled': True,
                'frame': 'ICRF',
                'name': '0926-039',
                'provenance': {
                    'line': 1792,
                    'source_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                },
                'ra_rad': 2.4808014991597886,
                'source_id': 'ICRF J092833.4-040908',
            },
            {
                'dec_rad': 0.1795077653986414,
                'enabled': True,
                'frame': 'ICRF',
                'name': '0943+105',
                'provenance': {
                    'line': 1849,
                    'source_sha256': '83abfa7c8ece43066cff93cd256e8744ecd46cdb4c1f6cde6ed4c411b0bab3bb',
                    'source_url': 'https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt',
                },
                'ra_rad': 2.559457713550112,
                'source_id': 'ICRF J094635.0+101706',
            },
        ],
        'system_instruments': {
            'feed-BADARY': {
                'carrier_id': 'BADARY',
                'measurement_model': None,
                'mount': {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]},
                'observation_contract': {'available': True, 'exclusive_resources': ['front-end'], 'unavailable': []},
                'title': 'Приёмник BADARY',
            },
            'feed-HART15M': {
                'carrier_id': 'HART15M',
                'measurement_model': None,
                'mount': {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]},
                'observation_contract': {'available': True, 'exclusive_resources': ['front-end'], 'unavailable': []},
                'title': 'Приёмник HART15M',
            },
            'feed-KALYAZIN': {
                'carrier_id': 'KALYAZIN',
                'measurement_model': None,
                'mount': {'position_m': [0.0, 0.0, 0.0], 'quaternion_wxyz': [1.0, 0.0, 0.0, 0.0]},
                'observation_contract': {'available': True, 'exclusive_resources': ['front-end'], 'unavailable': []},
                'title': 'Приёмник KALYAZIN',
            },
        },
        'target_observations_per_day': 1400,
    }
    common_station_BADARY = {
        'available': True,
        'az_acceleration_deg_s2': 5.0,
        'az_limits_deg': [-180.0, 540.0],
        'clock_noise': {'integrated_walk_s2_per_s3': 1e-33, 'random_walk_s2_per_s': 1e-26},
        'ecef_m': [-838200.9324, 3865751.5664, 4987670.908],
        'el_acceleration_deg_s2': 5.0,
        'el_limits_deg': [5.0, 90.0],
        'initial_state': {'az_deg': 180.0, 'el_deg': 45.0},
        'max_az_speed_deg_s': 10.0,
        'max_el_speed_deg_s': 10.0,
        'min_elevation_deg': 10.0,
        'name': 'BADARY',
        'station_id': 'BADARY',
        'wet_turbulence': {
            'cn_m_minus_one_third': 1e-07,
            'height_m': 1000.0,
            'quadrature_order': 16,
            'wind_enu_m_s': [5.0, 0.0, 0.0],
        },
    }
    common_station_KALYAZIN = {
        'available': True,
        'az_acceleration_deg_s2': 5.0,
        'az_limits_deg': [-180.0, 540.0],
        'clock_noise': {'integrated_walk_s2_per_s3': 1e-33, 'random_walk_s2_per_s': 1e-26},
        'ecef_m': [2731190.445, 2126198.279, 5339535.645],
        'el_acceleration_deg_s2': 5.0,
        'el_limits_deg': [5.0, 90.0],
        'initial_state': {'az_deg': 180.0, 'el_deg': 45.0},
        'max_az_speed_deg_s': 10.0,
        'max_el_speed_deg_s': 10.0,
        'min_elevation_deg': 10.0,
        'name': 'KALYAZIN',
        'station_id': 'KALYAZIN',
        'wet_turbulence': {
            'cn_m_minus_one_third': 1e-07,
            'height_m': 1000.0,
            'quadrature_order': 16,
            'wind_enu_m_s': [5.0, 0.0, 0.0],
        },
    }
    common_station_HART15M = {
        'available': True,
        'az_acceleration_deg_s2': 5.0,
        'az_limits_deg': [-180.0, 540.0],
        'clock_noise': {'integrated_walk_s2_per_s3': 1e-33, 'random_walk_s2_per_s': 1e-26},
        'ecef_m': [5085490.8006, 2668161.4281, -2768692.6691],
        'el_acceleration_deg_s2': 5.0,
        'el_limits_deg': [5.0, 90.0],
        'initial_state': {'az_deg': 180.0, 'el_deg': 45.0},
        'max_az_speed_deg_s': 2.0,
        'max_el_speed_deg_s': 1.0,
        'min_elevation_deg': 10.0,
        'name': 'HART15M',
        'station_id': 'HART15M',
        'wet_turbulence': {
            'cn_m_minus_one_third': 1e-07,
            'height_m': 1000.0,
            'quadrature_order': 16,
            'wind_enu_m_s': [5.0, 0.0, 0.0],
        },
    }
    world.additional = {
        'session-families': {
            **world.defaults('ScenarioGeneratorConfig'),
            'name': 'session-families',
            'provenance': {'purpose': 'technical_cpu_study', 'selection': 'physical session families before teacher restarts'},
            'config': {
                'generation': {
                    'families': [
                        {
                            'family_id': 'sweep-east',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 1.0},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 1.0},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 1.0},
                                        ],
                                    },
                                    'horizon_s': 560.0,
                                },
                            },
                            'seed': 81,
                            'split': 'train',
                        },
                        {
                            'family_id': 'paired-arcs',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-5': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-5',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 3.0},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 3.0},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 3.0},
                                        ],
                                    },
                                    'horizon_s': 900.0,
                                },
                            },
                            'seed': 82,
                            'split': 'train',
                        },
                        {
                            'family_id': 'reverse-calibration',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 1.5},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 1.5},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 1.5},
                                        ],
                                    },
                                    'horizon_s': 600.0,
                                },
                            },
                            'seed': 83,
                            'split': 'validation',
                        },
                        {
                            'family_id': 'return-scan',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-5': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-5',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 2.5},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 2.5},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 2.5},
                                        ],
                                    },
                                    'horizon_s': 850.0,
                                },
                            },
                            'seed': 84,
                            'split': 'validation',
                        },
                        {
                            'family_id': 'west-loop',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 1.8},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 1.8},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 1.8},
                                        ],
                                    },
                                    'horizon_s': 620.0,
                                },
                            },
                            'seed': 85,
                            'split': 'test',
                        },
                        {
                            'family_id': 'interleaved',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 2.2},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 2.2},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 2.2},
                                        ],
                                    },
                                    'horizon_s': 660.0,
                                },
                            },
                            'seed': 86,
                            'split': 'test',
                        },
                        {
                            'family_id': 'long-slow-drive',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-5': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-5',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-6': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-6',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-7': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-7',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-8': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-8',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 8.0},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 8.0},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 8.0},
                                        ],
                                    },
                                    'horizon_s': 1680.0,
                                },
                            },
                            'seed': 87,
                            'split': 'ood_test',
                        },
                        {
                            'family_id': 'long-repeat-session',
                            'instances': 1,
                            'intent': {
                                **deepcopy(common_experiment_intent),
                                'goals': {
                                    **deepcopy(common_goals),
                                    'items': {
                                        'scan-1': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-1',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-2': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-2',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-3': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-3',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-4': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-4',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                        'scan-5': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-5',
                                            'target_id': 'ICRF J073918.0+013704',
                                        },
                                        'scan-6': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-6',
                                            'target_id': 'ICRF J083740.2+245423',
                                        },
                                        'scan-7': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-7',
                                            'target_id': 'ICRF J092833.4-040908',
                                        },
                                        'scan-8': {
                                            **deepcopy(common_observation_goal),
                                            'name': 'scan-8',
                                            'target_id': 'ICRF J094635.0+101706',
                                        },
                                    },
                                },
                                'scenario': {
                                    **deepcopy(common_scenario_snapshot),
                                    'config': {
                                        **deepcopy(common_config),
                                        'stations': [
                                            {**deepcopy(common_station_BADARY), 'settle_s': 2.0},
                                            {**deepcopy(common_station_KALYAZIN), 'settle_s': 2.0},
                                            {**deepcopy(common_station_HART15M), 'settle_s': 2.0},
                                        ],
                                    },
                                    'horizon_s': 1280.0,
                                },
                            },
                            'seed': 88,
                            'split': 'ood_test',
                        },
                    ],
                    'max_instances': 8,
                },
            },
        },
    }
    return world
