"""Явные синтетические входы проверок конструктора антенной сети."""
from copy import deepcopy


def custom_network(catalogue):
    """Явные синтетические числа теста; пользовательский путь не вызывает demo."""
    entity = deepcopy(catalogue['input_forms']['antennaarray']['draft'])
    entity['name'] = 'own-network'
    entity['provenance'] = {'input_form': 'antennaarray', 'purpose': 'synthetic-test'}
    scene = entity['scenario']
    scene.update(epoch_utc='2026-01-01T00:00:00Z', horizon_s=180., time_quantum_s=5.)
    scene['config'] = {
        'stations': [{'station_id': 'my-station', 'name': 'My station',
            'ecef_m': [4517590., 0., 4487348.], 'initial_state': {'az_deg': 180., 'el_deg': 45.},
            'az_limits_deg': [-180., 540.], 'el_limits_deg': [5., 90.], 'min_elevation_deg': 10.,
            'max_az_speed_deg_s': 10., 'max_el_speed_deg_s': 10.,
            'az_acceleration_deg_s2': 5., 'el_acceleration_deg_s2': 5., 'settle_s': 2., 'available': True}],
        'sources': [{'source_id': 'my-source', 'ra_rad': 1., 'dec_rad': .8, 'frame': 'ICRF', 'enabled': True}],
        'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.},
        'minimum_stations_per_science_scan': 3, 'geometry_step_s': 5., 'scan_duration_range_s': [20., 30.],
        'planning_metrics': {'action_kinds': ['science_scan']},
        'objectives': [{'name': 'exposure', 'source': 'planning', 'metric': 'scheduled_time_s', 'unit': 's', 'direction': 'max'}],
    }
    station = scene['config']['stations'][0]
    for index, y in enumerate((-784471., 784471.), 1):
        scene['config']['stations'].append({**deepcopy(station), 'station_id': f'my-station-{index}',
                                           'ecef_m': [4448958., y, 4487348.]})
    entity['goals']['items'] = {'my-scan': {'name': 'my-scan', 'target_id': 'my-source', 'kind': 'science_scan',
        'duration_s': 25., 'windows': [{'name': 'window', 'start_s': 60., 'end_s': 100.}],
        'resources': ['my-station', 'my-station-1', 'my-station-2'], 'priority': 1., 'optional': False}}
    return entity

__test__ = False
