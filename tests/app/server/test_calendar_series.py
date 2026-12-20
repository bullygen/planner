"""The server pages recorded channels and reduces large external arrays without hydrating them."""

import json
from types import SimpleNamespace

from aps_app.projects.calendar.series import carrier_titles, instrument_title, saved_rows, window_groups
from planner.physics.astrometry import ARRAY_VISIBILITY_FORMAT
from planner.storage.local_project_store import ProjectStore


def test_plot_labels_distinguish_identical_titles_and_shared_models():
    world = {'components': [
        {'id': 'a', 'roles': ['carrier'], 'title': 'Антенна'},
        {'id': 'b', 'roles': ['carrier'], 'title': 'Антенна'},
        {'id': 'feed', 'roles': ['instrument'], 'title': 'Приёмник'},
    ], 'model_bindings': [
        {'component_id': 'a', 'input_ref': 'west'}, {'component_id': 'feed', 'input_ref': 'west'},
        {'component_id': 'b', 'input_ref': 'east'},
        {'component_id': 'a', 'input_ref': 'array'}, {'component_id': 'b', 'input_ref': 'array'},
    ]}
    assert carrier_titles(world) == {'west': 'Антенна, west', 'east': 'Антенна, east'}
    assert carrier_titles(None) == {}


def test_rejected_visibility_pages_keep_scan_and_receipts_on_the_selected_baseline(monkeypatch):
    from aps_app.projects.calendar import baselines as baselines
    spec = {'instrument': 'feed', 'band': 'GP2', 'clock_std_s': 0.}
    science = {'participants': dict.fromkeys(('a','b','c'),spec), 'receiver_id': 'ground', 'as_of_s': 10}
    late = {'observation':'third','baseline':['a','b'],'reason':'recordings_not_available',
            'receipts':{'a':{'status':'DELIVERED','received_at_s':9},'b':{'status':'LATE','received_at_s':11}}}
    global_loss = {'observation':'first','reason':'missing_executed_exposure'}
    other = {'observation':'second','baseline':['a','c'],'reason':'incompatible_channels'}
    dataset = SimpleNamespace(name='visibilities', snapshot=SimpleNamespace(config={'science':science}),
        provenance={'format_id':ARRAY_VISIBILITY_FORMAT,'model_results':{key:{'name':key} for key in science['participants']},
                    'rejected':[global_loss,other,late]})
    monkeypatch.setattr(baselines,'saved_rows',lambda *args:[])
    def page(offset, a='a', b='b'):
        streams = iter([('', '', dataset, dataset, 'records')])
        return baselines.baseline_page('study', streams, None,
                                       dataset=dataset.name,a=a,b=b,offset=offset,limit=1)
    first, second = page(0), page(1)
    assert first['records']==[] and first['next_offset'] is None
    assert first['rejections']==[global_loss] and first['rejection_count']==2 and first['next_rejection_offset']==1
    assert second['rejections']==[late] and second['next_rejection_offset'] is None
    assert page(0,None,None)['rejections']==[global_loss]


def test_instrument_series_use_the_world_mount_and_native_model_to_resolve_names():
    world = {
        'components': [{'id':'a', 'title':'КА-1'}, {'id':'b', 'title':'КА-2'}, {'id':'first', 'title':'Радиометр'},
                       {'id':'second', 'title':'Второй канал, КА-2'}],
        'mounts': [{'instrument_id':'first','carrier_id':'a'},{'instrument_id':'second','carrier_id':'b'}],
        'model_bindings': [{'input_ref':'left','component_id':'first','object_id':'instrument:receiver'},
                           {'input_ref':'right','component_id':'second','object_id':'instrument:receiver'}],
    }
    selection = {'instrument_id':'receiver','definition':{'title':'Приёмник'}}
    assert instrument_title(world,{**selection,'input_ref':'left'},'left')=='Радиометр, КА-1'
    assert instrument_title(world,{**selection,'input_ref':'right'},'right')=='Второй канал, КА-2'
    assert instrument_title(None,selection,'left')=='Приёмник, left'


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


def test_line_window_retains_original_brackets_and_scales_to_visible_segment():
    def render(pairs):
        return window_groups(((1,{'label':'power'},t,v) for t,v in pairs),4,6,line_context=True)
    page = render([(10.,100.),(0.,0.)])
    assert page['groups'][0]['points'] == [(0.,0.),(10.,100.)]
    assert 0 < page['axis']['range'][0] <= 40 < 60 <= page['axis']['range'][1] < 100
    assert render([(0.,1.),(2.,None),(10.,9.)])['groups'] == []
    assert render([(0.,1.),(3.,2.)])['groups'] == []
    assert render([(4.,2.),(6.,3.),(7.,5.)])['groups'][0]['points'] == [(4.,2.),(6.,3.)]
    assert render([(0.,1.),(5.,None),(10.,9.)])['groups'][0]['points'] == [(0.,1.),(5.,None),(10.,9.)]


def test_schedule_overview_covers_the_last_action_and_half_open_boundaries():
    from aps_app.projects.calendar import window
    actions = [SimpleNamespace(name=f'scan-{i}', goal_id='target', start_s=float(i), duration_s=1., resources=['station'],
                               kind='scan', target_id='source', block_id=None, locked=False) for i in range(20_000)]
    scene = SimpleNamespace(horizon_s=20_000., time_quantum_s=0.5, config={}, epoch_utc='2020-01-01T00:00:00Z',time_scale='UTC',
                            profile=SimpleNamespace(scheduler='gds'),provenance={})
    plan = SimpleNamespace(actions=actions,goals=SimpleNamespace(items={}),snapshot=scene, state_trace=[],
                           diagnostics={},status='DRAFT',checked_hash=None,violations=[],provenance={})
    page = window(plan,{})
    assert page['matched'] == 20_000 and len(page['actions']) == 100 and len(page['density']) == 96
    assert page['density'][-1]['end_s'] == 20_000 and page['density'][-1]['actions'] > 0
    zoom = window(plan,{},start_s=19_990,end_s=20_000)
    assert page['quantum_s'] == zoom['quantum_s'] == 0.5
    assert zoom['matched'] == 10 and zoom['actions'][-1]['id'] == 'scan-19999' and zoom['density'] == []


def test_recorded_gap_breaks_the_rendered_line_without_adding_a_value():
    pts=[(0,{'label':'Приёмник'},t,v) for t,v in [(0.,4.),(1.,None),(2.,5.),(3.,None),(4.,7.)]]
    data=window_groups(pts,0,4,bins=1)
    assert [p for p in data['groups'][0]['points'] if p[1] is not None]==[(0.,4.),(4.,7.)]
    assert (1.,None) in data['groups'][0]['points'] and (3.,None) in data['groups'][0]['points']


def test_matplotlib_labels_distinguish_small_changes_at_a_large_baseline():
    from aps_app.projects.calendar.axes import axis_ticks, clock_ticks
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


def test_external_twin_fields_keep_sensor_identity_clock_units_and_discrete_states():
    from aps_app.projects.calendar import channels as channels
    rows=[{'time_s':t,'station_id':'A','entry_state':{'ready_s':t-1,'sensor':[
        {'id':sensor,'voltage':voltage,'mode':mode,'enabled':mode=='on'} for sensor,voltage in pair]}}
        for t,mode,pair in [(3.,'off',[('red',4.),('blue',5.)]),(6.,'on',[('blue',7.),('red',None)])]]
    fields={}
    list(channels.discover(rows,'custom:','Двойник','Исполнение',{'/entry_state/sensor/*/voltage':'V'},fields))
    voltage=('entry_state','sensor',None,'voltage')
    identity = fields[voltage, 'number']['id']
    assert identity == 'custom:number/["entry_state","sensor",null,"voltage"]'
    assert channels.parse_path(identity.removeprefix('custom:number/')) == voltage
    assert fields[voltage,'number']['unit']=='V' and fields[voltage,'number']['kind']=='number'
    def get(key):
        return channels.sample_channel(rows,('entry_state','sensor',None,key),kind={'voltage':'number','enabled':'switch','mode':'category'}[key],
               reduce=lambda stream:window_groups(stream,0,9,line_context=True))
    assert [g['points'] for g in get('voltage')['groups']]==[[(2.,4.),(5.,None)],[(2.,5.),(5.,7.)]]
    assert get('mode')['axis']['labels']==['off','on']
    assert get('enabled')['axis']['labels']==['Нет','Да']
    rows.append({'other':{'sensor':2}})
    assert list(channels.observations(rows[-1]))==[]


def test_external_terminal_state_uses_its_recorded_clock(tmp_path):
    from aps_app.projects.calendar.channels import observations
    store=ProjectStore(tmp_path/'store')
    store.create('terminal')
    file=tmp_path/'final.json'
    file.write_text('{"servo":{"temperature":293.2},"voltage":4.5,"time_s":31}')
    ref=store.put_artifact_file('terminal',file,role='structured-payload',media_type='application/json')
    model=SimpleNamespace(payload_refs={'final_state':ref})
    rows=saved_rows(store,'terminal',model,'final_state')
    assert [(p,t,v) for row in rows for p,t,_,v in observations(row)]==[
        (('servo','temperature'),31,293.2),(('voltage',),31,4.5)]


def test_constraint_scope_keeps_other_scans_in_solver_assignments():
    from aps_app.projects.calendar.solver import inspector
    from aps_app.projects.calendar.series import project_series

    class Counted(list):
        reads = 0

        def __iter__(self):
            self.reads += 1
            return super().__iter__()

    windows = Counted()
    goals = {str(i): SimpleNamespace(name=str(i), resources=['dish'], windows=windows, duration_s=1.) for i in range(300)}
    view={'schema':'gds-search-view-1','goals':[{'goal':k,'values':[],'selected':-1} for k in goals]}
    trace={'series':[{'source':'placement_callback','constraint':'availability','goal':k,'points':[]} for k in goals]}
    plan=SimpleNamespace(diagnostics={'gds_search_view':view,'gds_suitability':trace},
                         goals=SimpleNamespace(items=goals),snapshot=SimpleNamespace(config={}),provenance={},violations=[])
    plan.actions = Counted(SimpleNamespace(name='a'+k, goal_id=k) for k in goals)
    plan.diagnostics['soft_constraints'] = {'rules': [
        {'constraint_name': k, 'samples': [{'action_id': 'a'+k, 'time_s': float(k), 'value': .8}]} for k in goals]}
    both = inspector(plan, section='both', goal='299')
    assert [r['goal'] for r in both['rules']] == [r['goal'] for r in both['input_goals']] == ['299']
    assert [r['goal'] for r in both['search']['goals']] == list(goals)
    curve = project_series('p', (), plan, 'suitability:299', 0., 300., store=None,
                           constraint_action='a299', constraint_goal='299')
    assert curve['groups'] == [{'label': '299', 'points': [(299., .8)]}]
    assert (windows.reads, plan.actions.reads) == (1, 1)
    assert len(inspector(plan, section='rules', goal='299')['search']['goals']) == 1
    assert len(view['goals']) == 300
    assert len(inspector(plan)['input_goals']) == 256
    assert inspector(plan, goal='unknown')['input_goals'] == []


def test_scientific_exposure_uses_published_clock_and_units_without_changing_records():
    from aps_app.projects.calendar.channels import measurement_rows, published_units
    dataset=SimpleNamespace(arrays={'units':{'flux_jy':'Jy','start_s':'s'}})
    units=published_units(dataset)
    records=[{'start_s':25.,'flux_jy':1.8},{'time_s':48.,'start_s':40.,'flux_jy':2.0},
             {'time_s':None,'start_s':70.,'flux_jy':2.2}]
    observed=list(measurement_rows(iter(records),units))
    assert [r['time_s'] for r in observed]==[25.,48.,None] and units['flux_jy']=='Jy'
    assert 'time_s' not in records[0]
    assert list(measurement_rows(records,{'start_s':'ms'}))==records


def test_calendar_ticks_and_action_starts_retain_utc_leap_seconds():
    from aps_app.projects.calendar.axes import clock_ticks, utc_labels
    epoch = '2016-12-31T23:59:60.250000000+00:00'
    ticks = clock_ticks(epoch, 0., 3.)
    assert .75 in ticks
    assert utc_labels(epoch, [0, .5, .75]) == [
        '2016-12-31T23:59:60.250000000Z', '2016-12-31T23:59:60.750000000Z',
        '2017-01-01T00:00:00.000000000Z']
    # Civil minute ticks after midnight are one SI second later than POSIX subtraction.
    epoch = '2016-12-31T23:50:00Z'
    ticks = clock_ticks(epoch, 0., 1280.)
    assert 601 in ticks and 600 not in ticks
    assert utc_labels(epoch, [601]) == ['2017-01-01T00:00:00.000000000Z']


def test_discrete_exposures_preserve_station_and_band_and_break_between_scans():
    from aps_app.projects.calendar.channels import sample_channel
    rows = [{'time_s': t + 1, 'start_s': t, 'end_s': t + 2, 'ground_station_id': station,
             'band': band, 'target_id': 'source', 'visibility_real': flux}
            for t in (0, 2, 20) for station, band, flux in [('A','GP3',1.), ('B','GP3',2.), ('A','GP4',3.)]]
    page = sample_channel(rows, ('visibility_real',), kind='number', timed_exposures=True,
                          reduce=lambda samples: window_groups(samples, 0, 24, line_context=True))
    assert len(page['groups']) == 3
    for group, value in zip(page['groups'], (1., 2., 3.), strict=True):
        assert group['points'] == [(1.,value), (3.,value), (4.,None), (21.,value)]


def test_radiometer_channels_break_between_the_actual_usable_exposures():
    from aps_app.projects.calendar.channels import discover, sample_channel
    rows = [{'time_s':t, 'usable_intervals_s':[[t,t+2],[t+3,t+4]],
             'channel_flux_jy':[3.,5.], 'exposure_s':3.} for t in (10.,50.)]
    fields = {}
    list(discover(rows, 'measure/', 'Измерения', 'receiver', {'exposure_s':'s'}, fields))
    exposure = fields[('exposure_s',), 'number']
    assert (exposure['id'], exposure['label'], exposure['unit']) == ('measure/number/["exposure_s"]','Экспозиция','s')
    samples = sample_channel(rows, ('exposure_s',), kind='number',
                             reduce=lambda stream:window_groups(stream,0,55,line_context=True))
    assert samples['groups'][0]['label'] == 'Экспозиция'
    assert samples['groups'][0]['points'] == [(10.,3.),(50.,3.)]
    data = sample_channel(rows,('channel_flux_jy',None),kind='number',usable_intervals=True,
                          reduce=lambda stream:window_groups(stream,0,55,line_context=True))
    for group, flux in zip(data['groups'],(3.,5.),strict=True):
        assert group['points'] == [(10.,flux),(14.,None),(50.,flux)]


def test_interval_integrated_signal_is_plotted_at_last_contributing_exposure_end():
    from aps_app.projects.calendar.channels import discover, label, measurement_rows, sample_channel
    row={'intervals_s':[[2.,3.],[8.,9.]],'signal':4.,'received_at_s':14.}
    fields = {}
    observed = list(discover(measurement_rows([row],{'intervals_s':'s'}), '', 'Измерения', 'receiver',
                             {'intervals_s':'s'}, fields))
    assert observed == [{**row,'time_s':9.,'start_s':8.,'end_s':9.}]
    interval = fields[('intervals_s',None,None),'number']
    assert (interval['label'],interval['unit']) == ('Границы интервалов','s')
    assert label(('reference_exposure_s',)) == 'Опорная экспозиция'
    assert label(('usable_intervals_s',)) == 'Границы полезных интервалов'
    assert label(('reference_usable_intervals_s',)) == 'Границы полезных интервалов опорной экспозиции'
    rows=measurement_rows([row,{**row,'intervals_s':[[12.,14.]]}],{'intervals_s':'s'})
    data=sample_channel(rows,('signal',),kind='number',timed_exposures=True,
                        reduce=lambda stream:window_groups(stream,0,15,line_context=True))
    assert data['groups'][0]['points']==[(9.,4.),(9.,None),(14.,4.)]
    assert 'time_s' not in row
    assert list(measurement_rows([row],{}))==[row]


def test_recorded_baseline_delays_have_gaps_between_scan_clocks():
    from aps_app.projects.calendar.channels import measurement_rows,sample_channel
    samples=[{'scan_id':'scan-'+str(t),'scan_start_s':t,'scan_end_s':t+4,'time_s':t+2,
              'station_a':'A','station_b':'B','observed_delay_s':1e-5} for t in (10.,80.)]
    rows=measurement_rows(samples,{'scan_start_s':'s','scan_end_s':'s'})
    data=sample_channel(rows,('observed_delay_s',),kind='number',timed_exposures=True,
                        reduce=lambda stream:window_groups(stream,0,90,line_context=True))
    assert data['groups'][0]['points']==[(12.,1e-5),(14.,None),(82.,1e-5)]
    assert 'start_s' not in samples[0]


def test_s09_visibility_offset_uses_the_precision_of_the_ticks():
    from math import ulp
    from aps_app.projects.calendar.axes import axis_ticks, _offset_label

    locations = [3.042902, 3.042904, 3.042906]
    axis = axis_ticks(3.042901, 3.0429065, locations=locations)
    assert axis['values'] == locations
    assert axis['offset'] == 3.0429000000000004
    assert axis['note'] == '×10⁻⁶ + 3,0429'
    assert _offset_label(axis['offset'], ulp(axis['offset'])) == '+ 3,0429000000000004'
