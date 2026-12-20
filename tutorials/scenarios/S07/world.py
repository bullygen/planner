# При ремонте GDS записывает пустой список фиксаций, если исходный план свободен.
# Меняем скорость дообучения. Бюджет scratch и предобучение остаются прежними.
# Одно уточнение вблизи лучшей скорости. Качество переноса оцениваем отдельно на holdouts.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('network-world', inputs={
        'input_files': {
            'VLBI_atmload4_12.cat': {
                'sha256': '3633d160e1a7f10330bd61d60f2b61043bdc64fb28476d38b5f5f52c36ec71a2',
                'size_bytes': 39451,
                'media_type': 'text/plain',
            },
            'VLBI_ocload_40.cat': {
                'sha256': 'df1b787eef346556ec5e28e5b42f0aea3c828e512ea64e3e114e7eb7bc4c4405',
                'size_bytes': 137510,
                'media_type': 'text/plain',
            },
            'antenna-info.cat': {
                'sha256': 'e4c1fce023cdb689761e2aa60f7ba3e42da082094320f3e89b50a1ef7f472fb5',
                'size_bytes': 85979,
                'media_type': 'text/plain',
            },
            'eop': {
                'sha256': '632cbf01c825c74e5cd2d32b47f81450bffed1de89155be90f9fbf9baee45694',
                'size_bytes': 3478920,
                'media_type': 'text/plain',
            },
            'ephemeris': {
                'sha256': 'ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b',
                'size_bytes': 112720608,
                'media_type': 'application/octet-stream',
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
                'snapshot': {'name': 'ground-network', 'goal_reference_fields': {}},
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
    common_action = {
        **world.defaults('Action'),
        'duration_s': 25.0,
        'kind': 'science_scan',
        'locked': False,
        'parameters': {'instrument_ids': ['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M']},
        'resources': ['BADARY', 'KALYAZIN', 'HART15M'],
    }
    common_observation_goal = {
        **world.defaults('ObservationGoal'),
        'duration_s': 25.0,
        'kind': 'science_scan',
        'optional': False,
        'parameters': {'instrument_ids': ['feed-BADARY', 'feed-KALYAZIN', 'feed-HART15M']},
        'priority': 1.0,
        'resources': ['BADARY', 'KALYAZIN', 'HART15M'],
    }
    states = [
        [
            0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817, 0.0,
            0.8333333333333334, 9.333333333333334, 0.0, 1.0, 0.1, 0.2,
        ],
        [
            0.772537560297509, -0.6349690684825307, 0.42113748678271146, 0.9069968121368132, 0.0,
            0.8333333333333334, 9.333333333333334, -0.45, 1.0, 0.1, 0.2,
        ],
        [
            0.6137416658791763, -0.7895069141963568, -0.0724106276587965, 0.99737490493899, 0.0,
            0.8333333333333334, 9.333333333333334, -0.725, 1.0, 0.1, 0.2,
        ],
        [
            0.5498084841006982, -0.83529074627395, 0.17854526984848584, 0.9839316981451158, 0.0,
            0.8333333333333334, 9.333333333333334, -0.95, 1.0, 0.1, 0.2,
        ],
    ]
    states_2 = [
        [
            0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817, 0.0,
            0.8333333333333334, 15.0, 0.0, 1.0, 0.3, 0.2,
        ],
        [
            0.6137416658791763, -0.7895069141963568, -0.0724106276587965, 0.99737490493899, 0.0,
            0.8333333333333334, 15.0, -0.45, 1.0, 0.3, 0.2,
        ],
        [
            0.772537560297509, -0.6349690684825307, 0.42113748678271146, 0.9069968121368132, 0.0,
            0.8333333333333334, 15.0, -0.7, 1.0, 0.3, 0.2,
        ],
        [
            0.5498084841006982, -0.83529074627395, 0.17854526984848584, 0.9839316981451158, 0.0,
            0.8333333333333334, 15.0, -0.925, 1.0, 0.3, 0.2,
        ],
        [
            0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817, 0.0,
            0.8333333333333334, 15.0, -1.125, 1.0, 0.3, 0.2,
        ],
    ]
    graph_outcome = {
        'objectives': {'ut1_uncertainty': 0.0005591821591068052},
        'search': {
            'fallback': {'reason': None, 'used': False},
            'mode': 'neural_proposal_gds_repair',
            'model_id': 'model-ae5989a4342eb97878c7a50d',
            'repair_calls': 1,
        },
        'simulation_success': True,
        'structural_feasible': True,
    }
    world.additional = {
        'training-trajectories': {
            **world.defaults('DataProduct'),
            'name': 'training-trajectories',
            'format_id': 'vlbi-slot-trajectories-1.0',
            'data': {
                'dataset_id': 'e2d140101fd9ac521ecace9f8e594e94c88bc835ae2169a91db937e738b188bd',
                'episode_index_sha256': 'eece7db562a078f15461379ea4bc144bd9292aa04948765e7b55ab98fa6ba6c7',
                'episodes': [
                    {
                        'episode_id': '43d997c96145645fd070af14e986f269a0537fc497c4f8244b9edb570f6026cd',
                        'evaluation_sha256': '3f854a16b242c40e8b8e3357c9c46b4830f1f6283adcdd361acfe68620a8e27e',
                        'execution_sha256': '08cd60fd2a51bff967ec2a7f647281d62fd30cf10979e6fa9e7fb168ac35002a',
                        'family_id': 'sweep-east',
                        'instance_id': '7f44fb54d9b400121f6b2d49e2bee7ed9d2498769b81880e5b3cd82b46479066',
                        'plan_sha256': '8b74945776736251aa956029e6c269714bbdb1b7ec5ef2f41173498400ae5a72',
                        'return_to_go': 0.1517031348899073,
                        'sigma_ut1_s': 0.0005591821591068052,
                        'simulation_success': True,
                        'slot_counts': [108, 108, 108, 108],
                        'slots': [13, 24, 33, 41],
                        'split': 'train',
                        'states': deepcopy(states),
                    },
                    {
                        'episode_id': '6db4ffc435136faec38031d4ec70d77e5ccd50069d0a887a6353951dea90f22b',
                        'evaluation_sha256': '90e4a85d78d2ef369c955988eff05f93868acad51bb132217511dfcf15721cc5',
                        'execution_sha256': '6021b07c30bfac18a17bd9658da8b9276f514e48a082971639c8d2f52947f338',
                        'family_id': 'sweep-east',
                        'instance_id': '7f44fb54d9b400121f6b2d49e2bee7ed9d2498769b81880e5b3cd82b46479066',
                        'plan_sha256': 'c3afdc0d842405ab7903e0843f9a989e027f7d8edbd80b688343540db1155fe9',
                        'return_to_go': -1.0,
                        'sigma_ut1_s': None,
                        'simulation_success': False,
                        'slot_counts': [108, 108, 108, 108],
                        'slots': [14, 24, 33, 41],
                        'split': 'train',
                        'states': [
                            [
                                0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817,
                                0.0, 0.8333333333333334, 9.333333333333334, 0.0, 1.0, 0.1, 0.2,
                            ],
                            [
                                0.772537560297509, -0.6349690684825307, 0.42113748678271146, 0.9069968121368132,
                                0.0, 0.8333333333333334, 9.333333333333334, -0.475, 1.0, 0.1, 0.2,
                            ],
                            [
                                0.6137416658791763, -0.7895069141963568, -0.0724106276587965, 0.99737490493899,
                                0.0, 0.8333333333333334, 9.333333333333334, -0.725, 1.0, 0.1, 0.2,
                            ],
                            [
                                0.5498084841006982, -0.83529074627395, 0.17854526984848584, 0.9839316981451158,
                                0.0, 0.8333333333333334, 9.333333333333334, -0.95, 1.0, 0.1, 0.2,
                            ],
                        ],
                    },
                    {
                        'episode_id': '2c0668a1ebc2e3083fc7725ee94c259186dc53c7b715e3889ad4d0551066dc91',
                        'evaluation_sha256': '2caa25a50b535970b4a3add2ee5d7475206a72ebb156c27567f4321261e2cc2e',
                        'execution_sha256': '1151f14c169378e9d94c9dd35d9d80f314cc288c4e82e6852b94822086ebd03f',
                        'family_id': 'sweep-east',
                        'instance_id': '7f44fb54d9b400121f6b2d49e2bee7ed9d2498769b81880e5b3cd82b46479066',
                        'plan_sha256': '5253394be4baabd9201bbb5d435a1791a867cfbc556f67745857b8311dffa034',
                        'return_to_go': 0.1517031348899073,
                        'sigma_ut1_s': 0.0005591821591068052,
                        'simulation_success': True,
                        'slot_counts': [108, 108, 108, 108],
                        'slots': [13, 24, 33, 41],
                        'split': 'train',
                        'states': deepcopy(states),
                    },
                    {
                        'episode_id': '87ae9e834a277f628fa1ba8acda2663c7544325310a8733c65a3c6f81f1abe7b',
                        'evaluation_sha256': '5e326c1d40e35b55a3fc75b11f89adfa11eb63c436f08da7eed37647558d7744',
                        'execution_sha256': '5393b61aaf80dd71ff9f788a1b5c0da655ea51c2f0b12796072d2079fdf1b98a',
                        'family_id': 'sweep-east',
                        'instance_id': '7f44fb54d9b400121f6b2d49e2bee7ed9d2498769b81880e5b3cd82b46479066',
                        'plan_sha256': '68e5fd4b7a41a02b4d0638c8c68e39946bcb2f8600565aa5a90e1cfad2d0e93d',
                        'return_to_go': 0.1517031348899073,
                        'sigma_ut1_s': 0.0005591821591068052,
                        'simulation_success': True,
                        'slot_counts': [108, 108, 108, 108],
                        'slots': [13, 24, 33, 41],
                        'split': 'train',
                        'states': deepcopy(states),
                    },
                    {
                        'episode_id': '32425da8a0f30441637cb0f41be0288ba8d5622ac3d64f017a565a75bf06c27d',
                        'evaluation_sha256': '479452ba570d9fd4d8628959e977ed0528884cf321196f70d7aa1d5e1fa12a20',
                        'execution_sha256': 'fc07889f8dfa6f479de67d9e5c954a0134d07450105801bad345124ef0edd650',
                        'family_id': 'paired-arcs',
                        'instance_id': 'a8c0732861d5ddb3b463f0e8aa57877dc5ee67368fe6bc88201a7386e8a96351',
                        'plan_sha256': '03508a19bd1160f5c0e40454f16be2b9294ab6f7b4ad4e2998f036daeea1d71a',
                        'return_to_go': 0.36498357677056587,
                        'sigma_ut1_s': 0.00017398493073254498,
                        'simulation_success': True,
                        'slot_counts': [176, 176, 176, 176, 176],
                        'slots': [13, 23, 32, 40, 52],
                        'split': 'train',
                        'states': deepcopy(states_2),
                    },
                    {
                        'episode_id': 'e7c1de958f8f82a62df8dceb10901787cdfdd51b45a31d79e99e55aed2e9ccd2',
                        'evaluation_sha256': '715264fdaae72fedc502d5dd8e9b999dff1a159d9068c2ec71a001cfea7efbc7',
                        'execution_sha256': '66826a21ab3c381645544f676d66405ad2771fa182db166593bc0c598170edc6',
                        'family_id': 'paired-arcs',
                        'instance_id': 'a8c0732861d5ddb3b463f0e8aa57877dc5ee67368fe6bc88201a7386e8a96351',
                        'plan_sha256': '5758a00b582c894932357f4652b7e48643da70d5d67889fc235540ae7eb5e046',
                        'return_to_go': -1.0,
                        'sigma_ut1_s': None,
                        'simulation_success': False,
                        'slot_counts': [176, 176, 176, 176, 176],
                        'slots': [13, 23, 34, 40, 52],
                        'split': 'train',
                        'states': [
                            [
                                0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817,
                                0.0, 0.8333333333333334, 15.0, 0.0, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.6137416658791763, -0.7895069141963568, -0.0724106276587965, 0.99737490493899,
                                0.0, 0.8333333333333334, 15.0, -0.45, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.772537560297509, -0.6349690684825307, 0.42113748678271146, 0.9069968121368132,
                                0.0, 0.8333333333333334, 15.0, -0.7, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.5498084841006982, -0.83529074627395, 0.17854526984848584, 0.9839316981451158,
                                0.0, 0.8333333333333334, 15.0, -0.975, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817,
                                0.0, 0.8333333333333334, 15.0, -1.125, 1.0, 0.3, 0.2,
                            ],
                        ],
                    },
                    {
                        'episode_id': '95fd5945217c5dfedf9efab87666b7e9318e3344805b08a7b900ade768aba942',
                        'evaluation_sha256': '93da5696166fe8df62f9d6d3011fc9523bdf2621c0cf3cee77a44b3d8ee68167',
                        'execution_sha256': '5dc7950d82606f5a4bd588b27d8112d8bd794b8473357ae200db87823bfb3583',
                        'family_id': 'paired-arcs',
                        'instance_id': 'a8c0732861d5ddb3b463f0e8aa57877dc5ee67368fe6bc88201a7386e8a96351',
                        'plan_sha256': '4ae533196d747725df1c6680f8a910154008fdcd0f6b2af86ce77011199a8586',
                        'return_to_go': 0.36498357677056587,
                        'sigma_ut1_s': 0.00017398493073254498,
                        'simulation_success': True,
                        'slot_counts': [176, 176, 176, 176, 176],
                        'slots': [13, 23, 32, 40, 52],
                        'split': 'train',
                        'states': deepcopy(states_2),
                    },
                    {
                        'episode_id': 'c637f927728badc4d801396e34e130940a61798f51c02202dbd220a218545548',
                        'evaluation_sha256': '25326bc0513bb1293b450449bd53fa9f041f510916756c9b848139db7fadcf87',
                        'execution_sha256': '07d11e196956af3e7a4b1f8889d2aa0731b55d64190594fe83665c8848d48887',
                        'family_id': 'paired-arcs',
                        'instance_id': 'a8c0732861d5ddb3b463f0e8aa57877dc5ee67368fe6bc88201a7386e8a96351',
                        'plan_sha256': '56a3406d8dadb21add4937115207d81c1be84fc8668bf1b2fbfd5892dfdbd2b0',
                        'return_to_go': -1.0,
                        'sigma_ut1_s': None,
                        'simulation_success': False,
                        'slot_counts': [176, 176, 176, 176, 176],
                        'slots': [14, 23, 32, 40, 52],
                        'split': 'train',
                        'states': [
                            [
                                0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817,
                                0.0, 0.8333333333333334, 15.0, 0.0, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.6137416658791763, -0.7895069141963568, -0.0724106276587965, 0.99737490493899,
                                0.0, 0.8333333333333334, 15.0, -0.475, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.772537560297509, -0.6349690684825307, 0.42113748678271146, 0.9069968121368132,
                                0.0, 0.8333333333333334, 15.0, -0.7, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.5498084841006982, -0.83529074627395, 0.17854526984848584, 0.9839316981451158,
                                0.0, 0.8333333333333334, 15.0, -0.925, 1.0, 0.3, 0.2,
                            ],
                            [
                                0.907593336611134, -0.419850372560355, 0.028234790899737756, 0.9996013188180817,
                                0.0, 0.8333333333333334, 15.0, -1.125, 1.0, 0.3, 0.2,
                            ],
                        ],
                    },
                ],
                'excluded': [],
                'features': [
                    'sin_ra',
                    'cos_ra',
                    'sin_dec',
                    'cos_dec',
                    'start_over_horizon',
                    'duration_over_30s',
                    'window_over_60s',
                    'time_since_last_end_over_200s',
                    'station_count_over_3',
                    'settling_over_10s',
                    'slowest_az_speed_over_10deg_s',
                ],
                'return_scale_s': 0.0001,
            },
        },
        'transfer-holdouts': {
            **world.defaults('DataProduct'),
            'name': 'transfer-holdouts',
            'format_id': 'vlbi-heldout-sessions-1.0',
            'data': {
                'base_intent': world.session(
                    model='earth-rotation-session',
                    horizon_s=620.0,
                    exposure_s=25.0,
                    settle_s=1.8,
                    seed=1529304190,
                    targets=[
                        'ICRF J094635.0+101706',
                        'ICRF J073918.0+013704',
                        'ICRF J083740.2+245423',
                        'ICRF J092833.4-040908',
                    ],
                    name='instance-9f6892943666a87310b1',
                    basis='80730bb85c333aaac655ee01ea9d5c9d1b957ebf2ba08635f5ef7c393876cabd',
                ),
                'cases': [
                    {
                        'choice_sha256': 'b93017959ff1595c4ca057bc55996e9d233d886893b26825afe62dd2169e81a8',
                        'family_id': 'west-loop',
                        'gds_outcome': {
                            'objectives': {'ut1_uncertainty': 0.00020351483519637283},
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_choice': {
                            'actions': [
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-2',
                                    'name': 'scan-2',
                                    'start_s': 65.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-3',
                                    'name': 'scan-3',
                                    'start_s': 120.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-4',
                                    'name': 'scan-4',
                                    'start_s': 165.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-1',
                                    'name': 'scan-1',
                                    'start_s': 205.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                            ],
                            'name': 'plan-repair-neural-proposal',
                            'status': 'FEASIBLE',
                            'violations': [],
                        },
                        'graph_outcome': deepcopy(graph_outcome),
                        'graph_plan_sha256': '19e7560ae2e0f492fa2690213316430cb9032576c98f7899202f971582fd8cb1',
                        'instance_id': '9f6892943666a87310b1e3d9d7ceb1df4dfa2b3b4a3fcf1dd2fc3a8aef5c1a2b',
                        'intent_changes': [],
                        'intent_sha256': '34679a6adc8ca218e42b99c16180f2ee68772f420e7630227ee9dbed137aba7f',
                        'seed': 1529304190,
                        'split': 'test',
                    },
                    {
                        'choice_sha256': 'ecd58d3be2e651b6620fba152810e752b6fe3746b99ccc9fb1ef127a97dd5c7b',
                        'family_id': 'interleaved',
                        'gds_outcome': {
                            'objectives': {'ut1_uncertainty': 0.00018797291532493768},
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_choice': {
                            'actions': [
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-1',
                                    'name': 'scan-1',
                                    'start_s': 65.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-3',
                                    'name': 'scan-3',
                                    'start_s': 120.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-4',
                                    'name': 'scan-4',
                                    'start_s': 165.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-2',
                                    'name': 'scan-2',
                                    'start_s': 205.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                            ],
                            'name': 'plan-repair-neural-proposal',
                            'status': 'FEASIBLE',
                            'violations': [],
                        },
                        'graph_outcome': deepcopy(graph_outcome),
                        'graph_plan_sha256': 'd2b059b165110c91392dc91cc243ee3d1c172fdc1f1bb07e7d2d6dff24d69d4c',
                        'instance_id': '79c732c324a495157032fc95088b485a39ed67daeed191a7baac5791eb4ec6d1',
                        'intent_changes': [
                            [['name'], 'instance-79c732c324a495157032'],
                            [['snapshot', 'horizon_s'], 660.0],
                            [['snapshot', 'config', 'stations', 0, 'settle_s'], 2.2],
                            [['snapshot', 'config', 'stations', 1, 'settle_s'], 2.2],
                            [['snapshot', 'config', 'stations', 2, 'settle_s'], 2.2],
                            [['snapshot', 'seed'], 2056826576],
                            [['goals', 'items', 'scan-1', 'target_id'], 'ICRF J073918.0+013704'],
                            [['goals', 'items', 'scan-2', 'target_id'], 'ICRF J094635.0+101706'],
                            [['seed'], 2056826576],
                        ],
                        'intent_sha256': '351205f2886f9134e3167324bd62c7dfbde52bea790e7a07960281efa01b556b',
                        'seed': 2056826576,
                        'split': 'test',
                    },
                    {
                        'choice_sha256': '19244e2ee904d079837785429912bf4a5b8f3b9b89632ec13635ec59f99b1353',
                        'family_id': 'long-slow-drive',
                        'gds_outcome': {
                            'objectives': {'ut1_uncertainty': 0.00015111501308215876},
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_choice': {
                            'actions': [
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-1',
                                    'name': 'scan-1',
                                    'start_s': 75.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-2',
                                    'name': 'scan-2',
                                    'start_s': 120.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-3',
                                    'name': 'scan-3',
                                    'start_s': 185.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-4',
                                    'name': 'scan-4',
                                    'start_s': 240.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-5',
                                    'name': 'scan-5',
                                    'start_s': 290.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-6',
                                    'name': 'scan-6',
                                    'start_s': 335.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-7',
                                    'name': 'scan-7',
                                    'start_s': 400.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-8',
                                    'name': 'scan-8',
                                    'start_s': 455.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                            ],
                            'name': 'plan-instance-f0e12e0c9bdc826e1049',
                            'status': 'FEASIBLE',
                            'violations': [],
                        },
                        'graph_outcome': {
                            'objectives': {'ut1_uncertainty': 0.00015111501308215876},
                            'search': {
                                'fallback': {'reason': 'OUT_OF_DISTRIBUTION', 'used': True},
                                'mode': 'neural_proposal_gds_repair',
                                'model_id': 'model-ae5989a4342eb97878c7a50d',
                                'repair_calls': 0,
                            },
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_plan_sha256': '6031a18d60c2de3e86ab3482bb1735ccc5960d6327c77697f9076087604e029e',
                        'instance_id': 'f0e12e0c9bdc826e1049a37bfc38c47124bc79002af6e4df83e9a0dd59193aa3',
                        'intent_changes': [
                            [['name'], 'instance-f0e12e0c9bdc826e1049'],
                            [['snapshot', 'horizon_s'], 1680.0],
                            [['snapshot', 'config', 'stations', 0, 'settle_s'], 8.0],
                            [['snapshot', 'config', 'stations', 1, 'settle_s'], 8.0],
                            [['snapshot', 'config', 'stations', 2, 'settle_s'], 8.0],
                            [['snapshot', 'seed'], 1321774097],
                            [
                                ['goals', 'items'],
                                {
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
                            ],
                            [['seed'], 1321774097],
                        ],
                        'intent_sha256': '79a075c39925c46f4bfcd6e5057c328c69a208fe1fe96388a4c1d5b5ad877bdb',
                        'seed': 1321774097,
                        'split': 'ood_test',
                    },
                    {
                        'choice_sha256': 'fcb5ec8ffcd054f7ba7d90da2329a60d5515a6640e91a40b28af2c458f37327d',
                        'family_id': 'long-repeat-session',
                        'gds_outcome': {
                            'objectives': {'ut1_uncertainty': 0.000158614085560826},
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_choice': {
                            'actions': [
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-1',
                                    'name': 'scan-1',
                                    'start_s': 65.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-2',
                                    'name': 'scan-2',
                                    'start_s': 120.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-3',
                                    'name': 'scan-3',
                                    'start_s': 165.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-4',
                                    'name': 'scan-4',
                                    'start_s': 205.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-5',
                                    'name': 'scan-5',
                                    'start_s': 265.0,
                                    'target_id': 'ICRF J073918.0+013704',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-6',
                                    'name': 'scan-6',
                                    'start_s': 320.0,
                                    'target_id': 'ICRF J083740.2+245423',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-7',
                                    'name': 'scan-7',
                                    'start_s': 365.0,
                                    'target_id': 'ICRF J092833.4-040908',
                                },
                                {
                                    **deepcopy(common_action),
                                    'goal_id': 'scan-8',
                                    'name': 'scan-8',
                                    'start_s': 405.0,
                                    'target_id': 'ICRF J094635.0+101706',
                                },
                            ],
                            'name': 'plan-instance-59e35019d915b3761d02',
                            'status': 'FEASIBLE',
                            'violations': [],
                        },
                        'graph_outcome': {
                            'objectives': {'ut1_uncertainty': 0.000158614085560826},
                            'search': {
                                'fallback': {'reason': 'OUT_OF_DISTRIBUTION', 'used': True},
                                'mode': 'neural_proposal_gds_repair',
                                'model_id': 'model-ae5989a4342eb97878c7a50d',
                                'repair_calls': 0,
                            },
                            'simulation_success': True,
                            'structural_feasible': True,
                        },
                        'graph_plan_sha256': 'd2eb48ef2c43860227f9878e3b6583ac4c169299b9cebad7fc2b03be9772cd89',
                        'instance_id': '59e35019d915b3761d02c0748d444d8522daeb6c8ac5666a520938165197118c',
                        'intent_changes': [
                            [['name'], 'instance-59e35019d915b3761d02'],
                            [['snapshot', 'horizon_s'], 1280.0],
                            [['snapshot', 'config', 'stations', 0, 'settle_s'], 2.0],
                            [['snapshot', 'config', 'stations', 1, 'settle_s'], 2.0],
                            [['snapshot', 'config', 'stations', 2, 'settle_s'], 2.0],
                            [['snapshot', 'seed'], 1075450273],
                            [
                                ['goals', 'items'],
                                {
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
                            ],
                            [['seed'], 1075450273],
                        ],
                        'intent_sha256': '1842ea259774f58c67b7578f4896d7de01c62699b998e2019cc1436cf14e4e6c',
                        'seed': 1075450273,
                        'split': 'ood_test',
                    },
                ],
                'dataset_id': 'e2d140101fd9ac521ecace9f8e594e94c88bc835ae2169a91db937e738b188bd',
                'graph_weights_sha256': 'ae5989a4342eb97878c7a50d2e671cf5d362fde180bfb4effc393a544f3e0344',
            },
        },
    }
    return world
