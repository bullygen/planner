# RA и Dec в радианах из строк снимка IERS. Это направления фазовых центров;
# поток, структура квазаров и чувствительность антенн из координат не выводятся.
# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
# EOP для геометрии L2/L3 интерполируется на начало сеанса; L4 читает весь C04.
# Координаты трёх станций и четырёх источников каталожные. Часы и механика приводов учебные.
# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
# Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.
# Подготовить физический вход без вычисления расписания или задержек.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('network-world', inputs=world_inputs())
    world.settings(
        system_id='Наземный интерферометр',
        epoch_utc='2014-04-23T13:00:00Z',
        horizon_s=1280.0,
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
                    'direction': 'max',
                    'metric': 'scheduled_time_s',
                    'name': 'scheduled_time',
                    'source': 'planning',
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
            {'name': 'scan-3', 'target_id': 'ICRF J092833.4-040908'},
            {'name': 'scan-4', 'target_id': 'ICRF J094635.0+101706'},
            {'name': 'scan-5', 'target_id': 'ICRF J073918.0+013704'},
            {'name': 'scan-6', 'target_id': 'ICRF J083740.2+245423'},
            {'name': 'scan-7', 'target_id': 'ICRF J092833.4-040908'},
            {'name': 'scan-8', 'target_id': 'ICRF J094635.0+101706'},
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
        goals=['scan-1', 'scan-2', 'scan-3', 'scan-4', 'scan-5', 'scan-6', 'scan-7', 'scan-8'],
        instrument_ids=['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M'],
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
    }


if __name__ == "__main__":
    world = make_world()
