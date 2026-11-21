"""The server pages recorded channels and reduces large external arrays without hydrating them."""

import json
from types import SimpleNamespace

from aps_app.projects.calendar_series import saved_rows, window_groups
from planner.storage.local_project_store import ProjectStore


def test_external_series_range_and_group_page(tmp_path):
    store = ProjectStore(tmp_path/'data')
    store.create('timeline')
    path = tmp_path/'telemetry.json'
    with path.open('w') as handle:
        handle.write('[')
        for i in range(100_000):
            if i:
                handle.write(',')
            handle.write(json.dumps({'time_s': i//10, 'station': i%10, 'signal': (i*7)%13}))
        handle.write(']')
    ref = store.put_artifact_file('timeline',path,role='structured-payload',media_type='application/json')
    def points():
        owner = SimpleNamespace(payload_refs={'telemetry': ref},telemetry=[])
        for row in saved_rows(store,'timeline',owner,'telemetry'):
            station = row['station']
            yield station, {'label': str(station)}, row['time_s'],row['signal']
    result = window_groups(points(), 2000, 7000, bins=4,offset=4,limit=2)
    assert result['next_offset'] == 6
    assert [g['label'] for g in result['groups']] == ['4','5']
    for group in result['groups']:
        assert len(group['points']) <= 16
        assert {min(v for _,v in group['points']),max(v for _,v in group['points'])} == {0,12}
        assert group['points'][0][0] == 2000 and group['points'][-1][0] == 7000


def test_empty_range_has_no_synthetic_endpoints():
    assert window_groups([(1,{'label':'resource'},1.,0.), (1,{'label':'resource'},13.,6.)],2.,12.) == {'groups':[], 'axis':None, 'next_offset':None}


def test_schedule_overview_covers_the_last_action_and_half_open_boundaries():
    from aps_app.projects.calendar import window
    actions = [SimpleNamespace(name=f'scan-{i}', goal_id='target', start_s=float(i), duration_s=1., resources=['station'],
                               kind='scan', target_id='source', locked=False) for i in range(20_000)]
    scene = SimpleNamespace(horizon_s=20_000., config={}, epoch_utc='2020-01-01T00:00:00Z',time_scale='UTC',
                            profile=SimpleNamespace(scheduler='gds'),provenance={})
    plan = SimpleNamespace(actions=actions,goals=SimpleNamespace(items={}),scenario=scene, state_trace=[],
                           diagnostics={},status='DRAFT',checked_hash=None,violations=[],provenance={})
    page = window(plan,{})
    assert page['matched'] == 20_000 and len(page['actions']) == 100 and len(page['density']) == 96
    assert page['density'][-1]['end_s'] == 20_000 and page['density'][-1]['actions'] > 0
    zoom = window(plan,{},start_s=19_990,end_s=20_000)
    assert zoom['matched'] == 10 and zoom['actions'][-1]['id'] == 'scan-19999' and zoom['density'] == []


def test_recorded_gap_breaks_the_rendered_line_without_adding_a_value():
    pts=[(0,{'label':'Приёмник'},t,v) for t,v in [(0.,4.),(1.,None),(2.,5.),(3.,None),(4.,7.)]]
    data=window_groups(pts,0,4,bins=1)
    assert [p for p in data['groups'][0]['points'] if p[1] is not None]==[(0.,4.),(4.,7.)]
    assert (1.,None) in data['groups'][0]['points'] and (3.,None) in data['groups'][0]['points']


def test_matplotlib_labels_distinguish_small_changes_at_a_large_baseline():
    from aps_app.projects.calendar_axes import axis_ticks, clock_ticks
    for bounds in [(1e9+.001,1e9+.006),(-1e9-.006,-1e9-.001),(1e-12,7e-12),(2e8,8e8),(5,5)]:
        axis=axis_ticks(*bounds,pad=True,count=4)
        assert len(axis['labels'])==len(set(axis['labels']))>=2
        assert max(map(len,axis['labels']))<=8
        for t,text in zip(axis['values'],axis['labels']):
            number=float(text.replace('−','-').replace(',','.'))
            from math import isclose
            assert isclose(number*10**axis['power']+axis['offset'],t,rel_tol=1e-15,abs_tol=1e-20)
        if bounds[0] in (1e9+.001,-1e9-.006): assert axis['offset'] and axis['note']
    storage=axis_ticks(369599999999600.,369600000000000.,pad=True,count=4)
    assert storage['note'] == '+ 3,696×10¹⁴'
    assert clock_ticks('2014-04-23T13:00:00Z',0,1280)==[0,300,600,900,1200]
