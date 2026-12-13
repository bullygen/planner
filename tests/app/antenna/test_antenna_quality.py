"""Статистика малой сети и HEALPix; без GDS, native SOAP, каталогов и реальных ПВЗ."""

import numpy as np
import pytest

from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.errors import PlannerError
from planner.plugins.science.antenna.antenna_quality import antenna_quality
from tests.fixtures.antenna import quality_fixture as fixture


def test_saved_quality_reaches_l1_and_plots_without_rerunning_geometry(monkeypatch):
    from tests.fixtures.antenna import demo_intent
    from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    from planner.operations.workflow import objective_values
    from planner.plugins.science.astrometry.views.quality_view import quality_metadata
    from planner.runtime.plots import render_plot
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
