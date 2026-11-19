"""Статистика малой сети и HEALPix; без GDS, native SOAP, каталогов и реальных ПВЗ."""
import math
from types import SimpleNamespace as NS

import numpy as np
import pytest
from astropy import units as u
from astropy_healpix import HEALPix

from planner.domain import Action, ScienceEvaluation, SyntheticDataset
from planner.errors import PlannerError
from planner.plugins.science.antenna.antenna_quality import antenna_quality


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
    monkeypatch.setattr('planner.plugins.science.antenna.antenna_quality.az_el', geometry)
    return execution, records, calls


def test_saved_quality_reaches_l1_and_plots_without_rerunning_geometry(monkeypatch):
    from tests.app.fixtures.antenna import demo_intent
    from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    from planner.operations.workflow import objective_values
    from planner.plugins.science.astrometry.antenna_quality_view import quality_metadata
    from aps_app.adapters.web.plots import render_plot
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
    from aps_app.adapters.web.api import create_app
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
