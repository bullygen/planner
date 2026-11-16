"""ВИРК-М/БРТК: только готовые отсчёты, без орбиты, SOAP или L4."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.adapters.web.plots import render_plot
from mission_planner.adapters.web.telemetry import telemetry_series, telemetry_summary
from mission_planner.app.extensions import ApplicationPlugin, TelemetryView
from mission_planner.app.registry import EngineRegistry
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import project_rows
from mission_planner.plugins.twin.spacecraft.spacecraft_link_views import window_records


def geometry(action='send-a', index=0, **changes):
    return {'action_id': action, 'link_index': index, 'ground_elevation_deg': 0.,
            'mount_solutions_deg': [[0., 15.], [180., 165.]], 'direction_mount': [1., 0., 0.],
            'mechanically_visible': True, 'radio_visible': False,
            'max_direction_rate_deg_s': .25, 'minimum_mean_direction_rate_deg_s': .3,
            'direction_rate_status': 'exceeded', 'dynamic_status': 'unknown_dynamic_margin', **changes}


def fixture(scenario='spacecraft'):
    return NS(state_trace=[{'time_s': 1., 'table': 'ephemeris', 'downlink_geometry': [geometry(), geometry('send-b', 1)]},
                          {'start_s': 0., 'time_s': 1., 'downlink_states': [
                              {'action_id': 'send-a', 'status': 'degraded', 'channels': [
                                  {'channel_id': 'a', 'status': 'active'}, {'channel_id': 'b', 'status': 'unavailable'}]}]},
                          {'time_s': 3., 'downlink_geometry': [geometry(ground_elevation_deg=20.,
                              mount_solutions_deg=[], minimum_mean_direction_rate_deg_s=None, direction_rate_status='insufficient_samples')]}],
              scenario=NS(scenario=scenario, epoch_utc='2026-01-01T00:00:00Z', config={}), violations=[])


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_nested_geometry_keeps_identity_units_unknown_and_input(scenario):
    item = fixture(scenario); before=deepcopy(item.state_trace)
    report=telemetry_summary(item)
    fields={f['field']: f for f in report['fields']}
    assert set(fields)=={'virk_ground_elevation_deg','virk_azimuth_deg','virk_elevation_deg',
        'virk_minimum_mean_direction_rate_deg_s','virk_max_direction_rate_deg_s',
        'virk_direction_x','virk_direction_y','virk_direction_z'}
    assert fields['virk_ground_elevation_deg']['unit']=='°'
    assert not fields['virk_ground_elevation_deg']['zero_limit']  # Предел станции не обязательно 0°.
    rate=fields['virk_minimum_mean_direction_rate_deg_s']
    assert rate['unit']=='°/с' and rate['model_status']==['exceeded']
    assert sum(g['samples'] for g in rate['groups'])==2  # None не превращается в 0.
    assert fields['virk_direction_x']['model_status']==['unknown_dynamic_margin']
    _, rows=telemetry_series(item,'virk_azimuth_deg')
    assert len(rows)==4 and all('решение' in r['label'] for r in rows)
    assert all(len(r['points'])==1 for r in rows)  # Нет подстановки старых решений на t=3.
    assert item.state_trace==before
    assert render_plot(item,'resources',field='virk_minimum_mean_direction_rate_deg_s').startswith(b'\x89PNG')


def test_projection_is_one_record_at_a_time_without_deepcopy():
    class Opaque:
        def __deepcopy__(self,memo):pytest.fail('Несвязанные payload не копируются')
    touched=[]
    def rows():
        for index in range(2):
            touched.append(index)
            yield {'time_s':index,'opaque':Opaque(),'downlink_geometry':[geometry()]}
    result=project_rows(rows(),None)
    assert touched==[]
    assert next(result)['time_s']==0 and touched==[0]
    assert next(result)['virk_ground_elevation_deg']==0 and touched==[0]
    assert next(result)['virk_elevation_deg']==15 and touched==[0]
    assert next(result)['virk_elevation_deg']==165 and touched==[0]
    assert next(result)['time_s']==1 and touched==[0,1]


def test_windows_keep_interval_boundaries_channels_and_sample_status():
    rows=list(window_records(fixture()))
    intervals=[r for r in rows if r['kind']=='interval']
    assert [(r['start_s'],r['end_s'],r['status']) for r in intervals]==[(0.,1.,'active'),(0.,1.,'unavailable')]
    assert 'БРТК A' in intervals[0]['label'] and 'БРТК B' in intervals[1]['label']
    samples=[r for r in rows if r['kind']=='sample']
    assert len(samples)==9 and all(r['start_s']==r['end_s'] for r in samples)
    assert samples[0]['status']=='unavailable' and samples[1]['status']=='active'
    assert samples[2]['status']=='unavailable' and samples[-1]['status']=='unknown'
    assert render_plot(fixture(),'downlink_windows').startswith(b'\x89PNG')


def test_missing_or_failed_trace_never_reuses_schedule_or_invents_windows():
    plan=fixture()
    twin=NS(schedule=plan,telemetry=[],feedback=NS(violations=[]),success=False)
    evaluation=NS(schedule=plan,twin=twin)
    assert telemetry_summary(evaluation)['fields']==[]
    assert list(window_records(evaluation))==[]
    with pytest.raises(PlannerError,match='PLOT_EMPTY'):render_plot(evaluation,'downlink_windows')
    twin.telemetry=[{'time_s':2.,'downlink_geometry':[geometry(radio_visible=None,mechanically_visible=None)]}]
    rows=list(window_records(evaluation))
    assert rows[0]['status']==rows[1]['status']=='unknown'
    assert render_plot(evaluation,'downlink_windows').startswith(b'\x89PNG')


def test_unknown_instrument_has_no_virk_interpretation():
    item=fixture('laboratory')
    assert telemetry_summary(item)['fields']==[]
    with pytest.raises(PlannerError,match='PLOT_KIND_INVALID'):render_plot(item,'downlink_windows')
    with pytest.raises(PlannerError,match='PLOT_EMPTY'):telemetry_series(item,'virk_azimuth_deg')


def test_another_instrument_projects_its_nested_signals_without_core_edits():
    def nested(rows,scenario):
        for row in rows:
            for sensor,value in row['measurements'].items():
                yield {'time_s':row['time_s'],'sensor':sensor,'voltage':value}
    provider=lambda scene:TelemetryView(describe=lambda key,scene:{'unit':'V'},
        group=lambda row,component:((row['sensor'],component),{'label':row['sensor']}),project_rows=nested)
    plugin=ApplicationPlugin(name='custom',telemetry_providers=(provider,))
    item=NS(state_trace=[{'time_s':0.,'measurements':{'one':0.,'two':2.}}],violations=[],scenario=NS(scenario='lab'))
    summary=telemetry_summary(item,plugins=(plugin,))
    assert len(summary['fields'])==1 and summary['fields'][0]['unit']=='V'
    assert telemetry_series(item,'voltage',plugins=(plugin,))[1]==[
        {'label':'one','points':[(0.,0.)]},{'label':'two','points':[(0.,2.)]}]


def test_authenticated_archived_plot_reads_twin_without_science_or_engines(tmp_path,monkeypatch):
    from fixtures.saved_evaluations import svlbi_evaluation as evaluation_fixture
    from mission_planner.storage.payloads import externalize
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','fixture-password','admin',bootstrap=True)
    store=app.state.store;project=store.create('links')
    evaluation=evaluation_fixture();evaluation.twin.telemetry=fixture().state_trace
    saved=externalize(evaluation,store,project.name,threshold_bytes=1)
    forbidden_paths={ref.relative_path for ref in saved.science.payload_refs.values()}
    project.add_item(saved);store.save(project.name,project);before=project.fingerprint()
    original=type(store).read_artifact;read=[]
    def read_artifact(self,project_id,reference):
        assert reference.relative_path not in forbidden_paths
        read.append(reference.relative_path)
        return original(self,project_id,reference)
    monkeypatch.setattr(type(store),'read_artifact',read_artifact)
    monkeypatch.setattr(EngineRegistry,'resolve',lambda *a,**k:pytest.fail('Просмотр не запускает L1–L4'))
    with TestClient(app) as client:
        url='/api/projects/links/objects/evaluation/plot/downlink_windows'
        assert client.get(url).status_code==401
        client.post('/api/session/login',json={'username':'operator','password':'fixture-password'})
        response=client.get(url)
        assert response.status_code==200 and response.content.startswith(b'\x89PNG')
        assert client.get('/api/extensions/downlink/downlink.js').status_code==200
        assert client.get('/api/extensions/downlink/downlink-plot-help.html').status_code==200
    assert read and store.open(project.name).fingerprint()==before
