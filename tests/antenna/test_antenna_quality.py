"""Статистика малой сети и HEALPix; без GDS, native SOAP, каталогов и реальных ПВЗ."""

from copy import deepcopy
import math
from types import SimpleNamespace as NS

import numpy as np
import pytest
from astropy import units as u
from astropy_healpix import HEALPix

from mission_planner.domain import Action, ScienceEvaluation, SyntheticDataset
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.antenna.antenna_quality import antenna_quality
from mission_planner.plugins.science.antenna.antenna_quality import coverage_configuration


def fixture(monkeypatch, *, nside=1):
    """Две равновеликие ячейки, три скана, одна не участвующая станция."""
    hp = HEALPix(nside=1, order='nested')
    lon, lat = hp.healpix_to_lonlat(np.array([0, 4]))
    sources = [dict(source_id=str(i), ra_rad=float(lon[i].to_value(u.rad)), dec_rad=float(lat[i].to_value(u.rad)),
                    frame='ICRF', quality={'custom_weight': float(2 + 2*i)}) for i in range(2)]
    stations = [dict(station_id=key) for key in ['A', 'B', 'C', 'unused']]
    scenario = NS(scenario='antennaarray', horizon_s=120., epoch_utc='2026-10-10T00:00:00Z', config={
        'sources': sources, 'stations': stations, 'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.},
        'science': {'sky_coverage': {'nside': nside, 'window_s': 30.}}})
    actions = [Action(name=f'scan-{i}', goal_id=f'g-{i}', kind='science_scan', target_id=str(i // 2),
                      start_s=40.*i, duration_s=20., resources=['A', 'B', 'C']) for i in range(3)]
    execution = NS(schedule=NS(scenario=scenario), executed_actions=actions)
    records = [{'scan_id': action.name} for action in actions for _ in range(3)]
    calls = []
    def geometry(source, station, epoch, t, eop):
        calls.append((station['station_id'], t))
        return math.degrees(source['ra_rad']), math.degrees(source['dec_rad'])
    monkeypatch.setattr('mission_planner.plugins.science.antenna.antenna_quality.az_el', geometry)
    return execution, records, calls


def test_network_scans_not_baselines_define_occupancy_and_all_stations_define_balance(monkeypatch):
    execution, records, calls = fixture(monkeypatch)
    before = deepcopy(execution.schedule.scenario.config)
    result = antenna_quality(execution, records)
    metrics, sky = result['metrics'], result['sky_coverage']
    assert result['station_scan_counts'] == {'A': 3, 'B': 3, 'C': 3, 'unused': 0}
    assert metrics['mean_stations_per_scan'] == 3 and metrics['minimum_stations_in_successful_scan'] == 3
    assert metrics['station_scan_count_std'] == pytest.approx(np.std([3, 3, 3, 0]))
    assert metrics['station_participation_entropy'] == pytest.approx(math.log(3))
    assert metrics['mean_source_quality_weight'] == pytest.approx(8/3)
    assert sky['npix'] == 12 and sky['pixel_area_sr'] == pytest.approx(math.pi / 3)
    assert sky['celestial']['pixel_ids'] == [0, 4] and sky['celestial']['counts'] == [2, 1]
    assert sky['celestial']['samples'] == 3
    assert metrics['celestial_direction_entropy'] == pytest.approx(-2/3*math.log(2/3)-1/3*math.log(1/3))
    assert metrics['celestial_occupied_pixel_fraction'] == 2/12
    assert metrics['min_station_occupied_pixel_fraction'] == 0
    assert sky['stations']['unused']['entropy'] is None
    assert sky['window_count'] == 4 and sky['empty_window_count'] == 1
    assert [row['index'] for row in sky['windows']] == [0, 1, 3]
    assert metrics['min_window_celestial_occupied_fraction'] == 0
    assert metrics['min_window_station_occupied_fraction'] == 0
    assert sky['windows'][0]['stations']['A']['samples'] == 1
    assert 'unused' not in sky['windows'][0]['stations']
    assert len(calls) == 9 and {t for _, t in calls} == {10., 50., 90.}
    assert execution.schedule.scenario.config == before


def test_sparse_high_resolution_has_no_full_sky_array_and_no_empty_window_expansion(monkeypatch):
    execution, records, _ = fixture(monkeypatch, nside=2**25)
    execution.schedule.scenario.horizon_s = 1e12
    result = antenna_quality(execution, records)['sky_coverage']
    assert result['npix'] == 12*(2**25)**2
    assert len(result['celestial']['pixel_ids']) == 2
    assert len(result['windows']) == 3 and result['window_count'] > 1e10


def test_window_statistics_measure_each_station_not_only_total_sky(monkeypatch):
    execution, records, _ = fixture(monkeypatch)
    config = execution.schedule.scenario.config
    config['stations'] = config['stations'][:3]
    config['science']['sky_coverage']['window_s'] = 40.
    result = antenna_quality(execution, records)
    assert result['metrics']['min_window_celestial_occupied_fraction'] == 1/12
    assert result['metrics']['min_window_station_occupied_fraction'] == 1/12
    assert result['sky_coverage']['empty_window_count'] == 0


def test_optional_coverage_and_missing_quality_do_not_invent_values(monkeypatch):
    execution, records, calls = fixture(monkeypatch)
    execution.schedule.scenario.config['science'].pop('sky_coverage')
    execution.schedule.scenario.config['sources'][0]['quality']['custom_weight'] = None
    result = antenna_quality(execution, records)
    assert result['metrics']['mean_source_quality_weight'] is None
    assert result['source_quality']['missing_scans'] == 2
    assert result['sky_coverage']['status'] == 'not_configured' and not calls
    assert 'celestial_direction_entropy' not in result['metrics']


def test_empty_or_failed_scans_are_not_successful_coverage(monkeypatch):
    execution, records, calls = fixture(monkeypatch)
    result = antenna_quality(execution, [])
    assert not calls
    assert result['sky_coverage']['celestial']['samples'] == 0
    assert result['metrics']['celestial_occupied_pixel_fraction'] == 0
    assert result['metrics']['celestial_direction_entropy'] is None
    execution.executed_actions.pop()
    with pytest.raises(PlannerError, match='ANTENNA_QUALITY_INVALID'):
        antenna_quality(execution, records)


@pytest.mark.parametrize('settings', [{}, {'nside': 3, 'window_s': 10.}, {'nside': True, 'window_s': 10.},
    {'nside': 2**30, 'window_s': 10.}, {'nside': 1, 'window_s': 0.}, {'nside': 1, 'window_s': float('nan')},
    {'nside': 1, 'window_s': 10., 'unknown': True}])
def test_invalid_coverage_rejected_before_data_generation(settings):
    from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    config = {'science': {'sky_coverage': settings, 'delay_model': {'engine': 'ariadna'}}}
    with pytest.raises(PlannerError, match='SKY_COVERAGE_INVALID'):
        coverage_configuration(config)
    with pytest.raises(PlannerError, match='SKY_COVERAGE_INVALID'):
        EopObservationEngine().generate(NS(schedule=NS(scenario=NS(config=config))))


@pytest.mark.parametrize('weight', [-1., float('inf'), True, '2'])
def test_invalid_policy_weight_is_not_a_physical_measurement(monkeypatch, weight):
    execution, records, _ = fixture(monkeypatch)
    execution.schedule.scenario.config['sources'][0]['quality']['custom_weight'] = weight
    with pytest.raises(PlannerError, match='ANTENNA_QUALITY_INVALID'):
        antenna_quality(execution, records)


def test_saved_quality_reaches_l1_and_plots_without_rerunning_geometry(monkeypatch):
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    from mission_planner.operations.workflow import objective_values
    from mission_planner.scenarios.antenna.antenna_quality_view import quality_metadata
    from mission_planner.adapters.web.plots import render_plot
    execution, records, calls = fixture(monkeypatch)
    quality = antenna_quality(execution, records)
    # Независимая малая линейная задача подтверждает перенос результатов через infer.
    scenario = demo_intent(scan_count=1).scenario
    scenario.config['science'] = {'prior_covariance_scaled': np.eye(3).tolist()}
    data = SyntheticDataset(name='fixture', scenario=scenario, schedule_hash='fixture',
        records=[{'scan_end_s': 20.}]*3, arrays={'antenna_quality': quality, 'design': np.eye(3).tolist(),
        'covariance': np.eye(3).tolist(), 'residual': [0., 0., 0.], 'truth_scaled': [0., 0., 0.],
        'parameter_scales': [1., 1., 1.], 'parameter_names': ['xp', 'yp', 'ut1']})
    science = FisherScienceEngine().infer(data)
    execution.schedule.scenario.config['objectives'] = [dict(name='sky', source='science',
        metric='celestial_occupied_pixel_fraction', direction='max', unit='%')]
    assert objective_values(execution.schedule, science, execution)['sky'] == pytest.approx(100./6)
    before = len(calls)
    metadata = quality_metadata(science)
    assert metadata['station_ids'] == ['A', 'B', 'C', 'unused'] and 'counts' not in metadata
    for kind, field in [('antenna_participation', None), ('antenna_sky', None),
                        ('antenna_sky', 'station:A'), ('antenna_coverage_time', None),
                        ('antenna_coverage_time', 'station:A')]:
        assert render_plot(science, kind, field=field).startswith(b'\x89PNG')
    with pytest.raises(PlannerError, match='PLOT_EMPTY'):
        render_plot(science, 'antenna_sky', field='station:unused')
    assert len(calls) == before


def test_http_catalogue_requires_login_and_has_no_histogram_payload(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    execution, records, _ = fixture(monkeypatch)
    quality = antenna_quality(execution, records)
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'only-a-local-test-password', 'admin', bootstrap=True)
    project = app.state.store.create('quality')
    project.add_item(ScienceEvaluation(name='result', metrics=quality['metrics'], metric_units=quality['metric_units'],
                                     inference={'antenna_quality': quality}))
    app.state.store.save(project.name, project)
    url = '/api/projects/quality/objects/result'
    with TestClient(app) as client:
        assert client.get(url+'/tasks/antenna_quality').status_code == 401
        assert client.post('/api/session/login', json={'username':'operator', 'password':'only-a-local-test-password'}).status_code == 200
        result = client.get(url+'/tasks/antenna_quality')
        assert result.status_code == 200 and result.json()['nside'] == 1
        assert 'pixel_ids' not in result.text
        assert client.get(url+'/plot/antenna_sky?field=station:A').status_code == 200


def test_one_synthetic_scan_flows_from_l3_through_real_delay_generator():
    """Один scan/3 delays: полная ARIADNA с явными каталогами, без поиска GDS."""
    from mission_planner.domain import ScheduleCandidate
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    from astrometry.ariadna_cases import scientific_intent
    intent = scientific_intent()
    intent.scenario.config['science']['sky_coverage'] = {'nside': 2, 'window_s': 60.}
    for source in intent.scenario.config['sources']:
        source['quality'] = {'custom_weight': 2.}
    goal = intent.goals.get('scan-0')
    action = Action(name='scan-0', goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=60., duration_s=25., resources=goal.resources)
    plan = check_schedule(ScheduleCandidate(name='one-scan', scenario=intent.scenario, goals=intent.goals, actions=[action]))
    twin = AntennaTwin().simulate_nominal(plan)
    assert twin.success
    data = EopObservationEngine().generate(twin)
    science = FisherScienceEngine().infer(data)
    assert len(data.records) == 3 and science.metrics['successful_scans'] == 1
    assert data.arrays['antenna_quality']['sky_coverage']['celestial']['samples'] == 1
    assert science.metrics['mean_stations_per_scan'] == 3 and science.metrics['mean_source_quality_weight'] == 2.
    assert science.metrics['celestial_occupied_pixel_fraction'] == pytest.approx(1 / 48)
