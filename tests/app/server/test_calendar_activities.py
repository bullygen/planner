"""Saved action actors, drive intervals and logical identity in the calendar API."""
from types import SimpleNamespace as NS
from planner.runtime.telemetry.schedule_activities import ActivityProjection, drive_intervals, participant_intervals
from .test_project_http import clients as clients


def action(name='a',kind='science_scan',resources=('spacecraft','station:A'),**parameters):
    return NS(name=name,goal_id=name,kind=kind,target_id='source',start_s=20.,duration_s=5.,
              resources=resources,parameters=parameters)


def test_joint_scan_colours_each_operation_on_its_physical_actor():
    cfg={'stations':[{'station_id':'A','name':'A'}], 'svlbi_receivers':{
        'flight':{'band':'X','carrier':'spacecraft'}, 'ground':{'band':'X','carrier':'station:A'}}}
    plan=NS(scenario=NS(scenario='svlbi',config=cfg,provenance={}))
    scan=action(ground_station_ids=['A'],bands=['X'])
    projection=ActivityProjection(plan,executed=[scan])
    rows={r['actor']:(r['mode'],r['basis']) for r in projection.project(scan)}
    assert rows=={'spacecraft':('hold','executed_action'), 'station:A':('track','geometric_track'),
                  'flight':('expose','executed_action'), 'ground':('expose','plan')}
    assert drive_intervals([],0,30,projection,{'a':scan},{'a'},0,100)==[]


def test_reference_exposure_and_body_recovery_have_different_actors_and_modes():
    config={'system_instruments':{'dish':{'title':'Feed'}},
            'science':{'radiometer':{'on_off_pairs':[{'on_goal':'on','off_goal':'off'}]}}}
    proj=ActivityProjection(NS(scenario=NS(config=config,scenario='spacecraft')))
    for name, mode in [('on','on_source'),('off','reference')]:
        parts=proj.project(action(name,'point',('spacecraft','dish'),produces_observations=True))
        assert {(p['actor'],p['mode']) for p in parts}=={('dish',mode),('spacecraft','hold')}
    for kind, command, mode in [('slew','slew','slew'),('momentum_dump','dump','dump'),
                                ('stabilize_after_dump','stop','stabilize')]:
        parts=proj.project(action(kind,kind,('spacecraft',),soap={'kind':command}))
        assert [(p['actor'],p['mode']) for p in parts]==[('spacecraft',mode)]


def test_axis_motion_keeps_real_start_when_scan_is_outside_viewport():
    proj=ActivityProjection(NS(scenario=NS(scenario='antennaarray',config={'stations':[{'station_id':'A'}]})))
    scan=action(resources=['A'])
    trace=[{'action_id':'a','station_id':'A','time_s':20.,'slew_start_s':2.,'drive_model':'continuous-tracking-v3',
            'movement':{'acquisition_s':4.,'settle_s':1.}}]
    pieces=drive_intervals(trace,0.,19.,proj,{'a':scan},set(),0,100)
    assert [(p['actor'],p['mode'],p['start_s'],p['duration_s']) for p in pieces]==[
        ('A','slew',2.,4.),('A','settle',6.,1.),('A','track',7.,13.)]
    assert all(p['basis']=='drive_trace' and p['action_id']=='a' for p in pieces)
    assert drive_intervals(trace,25.,50.,proj,{'a':scan},set(),0,100)==[]


def test_provider_can_describe_work_without_adding_a_resource_or_claiming_execution():
    scan=action('science', 'sample', ['spectrometer'])
    scan.provenance={'calendar_modes':{'spectrometer':'Считывание', 'other':'dump'}}
    proj=ActivityProjection(NS(scenario=NS(scenario='laboratory',config={})),executed=[scan])
    assert proj.project(scan)==[{'actor':'spectrometer','mode':'Считывание','basis':'declared_mode','role':'resource'}]

def test_transmitter_tracking_covers_contact_and_stops_at_its_last_sample():
    first, second = action('first'), action('second')
    first.start_s, second.start_s = 5., 20.
    links = {a.name:{'sender':'craft', 'transmitter_component_id':'radio', 'receiver_component_id':'station'} for a in (first,second)}
    plan = NS(actions=[first,second], scenario=NS(config={'system_transfers':links, 'system_programs':{
        'craft':{'transfer_goals':{'first':['tx1'], 'second':['tx2']}}}}))
    samples = [('tx1',0,'acquire'), ('tx1',2,'track'), ('tx1',5,'transmit'), ('tx1',7,'transmit'),
               ('tx2',17,'track'), ('tx2',20,'transmit'), ('tx2',22,'transmit')]
    rows = [{'transmitter_axes':[{'action_id':key,'time_s':t,'mode':mode}]} for key,t,mode in samples]
    result = participant_intervals(plan, {}, [('craft',rows)], 0, 25, {'first','second'}, 0, 100)
    assert [(m['action_id'],m['mode'],m['start_s'],m['duration_s']) for m in result] == [
        ('first','mount_acquire',0,2), ('first','mount_track',2,5), ('second','mount_track',17,5)]
    assert all(m['actor']=='radio' and m['basis']=='mount_trace' for m in result)


def test_native_transmission_and_saved_drive_use_same_physical_antenna():
    tx = action('send','downlink_a',['brtk_a'])
    plan = NS(actions=[tx], scenario=NS(scenario='spacecraft',provenance={},
        config={'system_transmitters':{'flight-radio':{'channel_id':'a','title':'Бортовая антенна'}}}))
    world = {'components':[{'id':'radio-1','title':'Передатчик 1','roles':['transmitter'],'kind':'antenna'}],
             'model_bindings':[{'component_id':'radio-1','input_ref':'flight','object_id':'transmitter:flight-radio'}]}
    projection = ActivityProjection(plan,world,executed=[tx])
    tx.provenance = {'calendar_modes':{'brtk_a':'lock'}}
    assert [(p['actor'],p['mode'],p['basis']) for p in projection.project(tx)] == [
        ('radio-1','transmit','executed_action'), ('radio-1','mount_track','declared_mode')]
    samples = [{'transmitter_axes':[{'action_id':'send','channel_id':'a','station_id':'station',
               'time_s':t,'mode':mode}]} for t,mode in [(16,'acquire'),(18,'track'),(20,'transmit'),(25,'transmit')]]
    moves = participant_intervals(plan,world,[(None,samples)],21,24,{'send'},0,100,projection=projection)
    assert [(m['actor'],m['start_s'],m['duration_s'],m['mode'],m['target']) for m in moves] == [
        ('radio-1',18,7,'mount_track','station')]


def test_unbound_downlink_uses_one_lane_per_native_channel():
    projection=ActivityProjection(NS(scenario=NS(scenario='spacecraft',config={})))
    parts=projection.project(action('send','downlink',['brtk_a','brtk_b'],channel_ids=['a','b']))
    assert [(p['actor'],p['mode'],p['basis']) for p in parts]==[
        ('brtk_a','transmit','plan'),('brtk_b','transmit','plan')]


def test_calendar_moves_only_actions_with_one_original_request():
    from aps_app.projects.calendar import window
    from planner.domain import Action, EngineProfile, Goals, ScenarioSnapshot, ScheduleCandidate

    scene = ScenarioSnapshot(name='scene', scenario='spacecraft', profile=EngineProfile(name='profile'),
                             epoch_utc='2026-01-01T00:00:00Z', horizon_s=60., time_quantum_s=1.)
    kinds = [('hold','attitude_hold'), ('scan','point'), ('send','downlink'), ('shared','point')]
    actions = [Action(name=name, goal_id='g-'+name, target_id='source', start_s=5.*i, duration_s=5.,
                      resources=['spacecraft'], kind=kind) for i, (name, kind) in enumerate(kinds)]
    plan = ScheduleCandidate(name='plan', scenario=scene, goals=Goals(name='goals'), actions=actions)

    def locks():
        return {row['id']:row['locked'] for row in window(plan, {})['actions']}

    assert not any(locks().values())
    plan.scenario.provenance['system_program'] = {
        'system_name':'world', 'observation_goals':{'first':['g-scan'], 'second':['g-shared']},
        'transfer_goals':{'link':['g-send'], 'other':['g-shared']}}
    before = plan.to_dict()
    assert locks() == {'hold':True, 'scan':False, 'send':False, 'shared':True}
    assert plan.to_dict() == before
    plan.scenario.config.update(past_until_s=10., locked_actions=[actions[2].to_dict()])
    assert all(locks().values())
    plan.scenario.config.clear()
    plan.actions[1].locked = True
    plan.actions[2].block_id = 'session'
    assert all(locks().values())


def test_calendar_file_uses_the_authorized_full_result_and_creates_a_revision(clients):
    import json
    from aps_app.jobs.worker import run_worker
    from tests.fixtures.antenna import demo_intent

    app, users = clients
    owner = users['owner']
    root = owner.post('/api/v1/projects', json={'title':'Calendar'}).json()
    project = '/api/v1/projects/' + root['project_id']
    work = project + '/branches/work'
    assert owner.post(project+'/branches', json=dict(revision=root['revision'],branch_id='work')).status_code == 200
    experiment = demo_intent(scan_count=2)
    accepted = owner.post(work+'/configure', json=dict(base_revision=root['revision'],entity=experiment.to_dict()))
    assert accepted.status_code == 200, accepted.text
    revision = accepted.json()['revision']
    submitted = owner.post(work+'/jobs', headers={'Idempotency-Key':'plan'}, json=dict(
        revision=revision, operation='schedule', object_name=experiment.name, attributes={}))
    assert submitted.status_code == 200, submitted.text
    job = submitted.json()['job_id']
    run_worker(app.state.store.root, once=True, job_id=job)
    recent = owner.get(work+'/runs?by_completion=true').json()['runs']
    assert recent[0]['id'] == job and recent[0]['updated_at'] >= recent[0]['created_at']
    assert owner.get(project+'/branches/main/runs?by_completion=true').json()['runs'] == []
    url = project+'/jobs/'+job+'/calendar'
    page = owner.get(url+'?limit=1')
    assert page.status_code == 200, page.text
    first, = page.json()['actions']
    import base64
    from aps_app.scripts.results import browser_inputs, resolve
    response = owner.get(url+'/catalogue')
    assert response.status_code == 200, response.text
    report = response.json()
    assert first['session_number'] == 1 and first['request_id'] == report['sessions'][0]['request_id']
    assert len(report['sessions']) == 2 and len(report['sources']) == 4
    assert report['summary']['executed_sessions'] is None
    assert users['stranger'].get(url+'/catalogue').status_code == 404
    spec = {'catalog':dict(job_id=job,revision=revision,step=None,variant=None,catalogue=True)}
    service = app.state.project_service
    local = browser_inputs(service, root['project_id'], revision, {}, spec)
    assert json.loads(base64.b64decode(local['catalog']['bytes'])) == report
    refs, _ = resolve(service, root['project_id'], spec, {}, revision)
    assert json.loads(service.store.read_artifact(root['project_id'], refs['catalog'])) == report
    compared = owner.get(url+'/compare', params={'other_job':job})
    assert compared.status_code == 200, compared.text
    assert compared.json()['unchanged'] == 2
    assert users['stranger'].get(url+'/compare', params={'other_job':job}).status_code == 404
    assert owner.get(url+'/compare', params={'other_job':'missing'}).status_code == 404
    preview = owner.post(url+'/preview', json=dict(branch='work',step=None,changes=[],action_id=first['id'],forecast=True))
    assert preview.status_code == 200, preview.text
    assert len(preview.json()['group']) == 2
    request = dict(branch='work', step=None, changes=[dict(action_id=first['id'], patch={'locked':True})])
    original = owner.post(url+'/file', json=request).json()['content']
    download = owner.post(url+'/file', json=dict(request, readable=True))
    assert download.status_code == 200, download.text
    content = download.json()['content']
    assert '\n  "actions": [\n    {' in content
    assert '\n' not in original and json.loads(content) == json.loads(original)
    file = json.loads(content)
    assert len(file['actions']) == 2 and file['source']['revision'] == revision
    assert first['id'] in owner.get(url+'/slots?branch=work').json()['used_ids']
    assert users['stranger'].post(url+'/file', json=request).status_code == 404
    assert owner.put(project+'/members/editor',json=dict(role='reader',read_paths=['/items/'+experiment.name])).status_code == 200
    assert users['editor'].post(url+'/file',json=request).status_code == 403
    upload = dict(content=content, base_revision=revision, name='imported', job=job, step=None)
    headers = {'Idempotency-Key':'upload'}
    assert users['editor'].post(work+'/calendar',json=upload,headers=headers).status_code == 403
    file['actions'][0]['resources'] = []
    rejected = owner.post(work+'/calendar',json=dict(upload,content=json.dumps(file)))
    assert rejected.status_code == 400
    assert owner.get(work).json()['revision'] == revision
    saved = owner.post(work+'/calendar',json=upload,headers=headers)
    assert saved.status_code == 200, saved.text
    receipt = saved.json()
    assert receipt['revision'] != revision and receipt['changes'][0]['patch']['duration_s'] == first['duration_s']
    assert owner.post(work+'/calendar',json=upload,headers=headers).json()['revision'] == receipt['revision']
    assert owner.post(work+'/calendar',json=dict(upload,name='stale')).status_code == 409
    draft = owner.get(work).json()['project']['items']['imported']
    assert draft['status'] == 'DRAFT' and not draft['checked_hash']
    assert next(a for a in draft['actions'] if a['name']==first['id'])['locked']
    assert not owner.get(url+'?limit=1').json()['actions'][0]['locked']


def test_calendar_blocks_resolve_in_the_selected_branch_and_survive_exchange(clients):
    from aps_app.jobs.worker import run_worker
    from tests.fixtures.antenna import demo_intent, scan_pair

    app, users = clients
    client = users['owner']
    root = client.post('/api/v1/projects', json={'title':'Blocks'}).json()
    project = '/api/v1/projects/' + root['project_id']
    branches = project + '/branches'
    work = branches + '/work'
    client.post(branches, json=dict(revision=root['revision'], branch_id='work')).raise_for_status()
    task = demo_intent(scan_count=2)
    task.goals.get('scan-0').windows[0].set({'start_s':120., 'end_s':145.})
    def save(obj, revision):
        response = client.post(work+'/configure', json=dict(entity=obj.to_dict(), base_revision=revision))
        assert response.status_code == 200, response.text
        return response.json()['revision']

    revision = save(task, root['revision'])
    client.post(branches, json=dict(revision=revision, branch_id='other')).raise_for_status()
    job = client.post(work+'/jobs', headers={'Idempotency-Key':'plan'}, json=dict(
        revision=revision, operation='schedule', object_name=task.name, attributes={})).raise_for_status().json()['job_id']
    run_worker(app.state.store.root, once=True, job_id=job)
    url = project+'/jobs/'+job+'/calendar'
    assert client.get(url).json()['local_window'] is True

    from aps_app.projects.calendar import window
    from planner.domain import ScheduleCandidate
    stored = client.get(project+'/jobs/'+job+'/result').raise_for_status().json()['result']
    stored['diagnostics']['engine']['capabilities'] = {'local_window':False}
    assert not window(ScheduleCandidate.from_dict(stored), {})['local_window']
    from planner.plugins.scheduler.windows import WindowScheduler
    stored['diagnostics']['engine'] = WindowScheduler().spec.to_dict()
    limited = window(ScheduleCandidate.from_dict(stored), {})
    assert limited['local_window'] and not limited['global_repair']

    # The block was added after the original calculation.
    head = save(scan_pair(task), revision)
    def blocks(branch):
        options = client.get(url+'/slots', params={'branch':branch}).raise_for_status().json()
        return [s for s in options['slots'] if s['kind'] == 'block']
    assert not blocks('other')
    block, = blocks('work')
    assert block['duration_s'] == 45. and len(block['members']) == 2
    assert users['stranger'].get(url+'/slots?branch=work').status_code == 404
    change = dict(action_id='pair', insert={k:block[k] for k in ('block_name','block_hash')},
                  patch=dict(start_s=60., duration_s=45.))
    draft = dict(branch='work', step=None, changes=[change])
    preview = client.post(url+'/preview', json=dict(draft, action_id='pair')).raise_for_status().json()
    assert not next(row for row in preview['starts'] if row['start_s'] == 60.)['conflicts']
    content = client.post(url+'/file', json=draft).raise_for_status().json()['content']
    upload = dict(content=content, base_revision=revision, name='added', job=job, step=None)
    assert client.post(branches+'/other/calendar', json=upload).status_code == 400
    assert client.get(branches+'/other').json()['revision'] == revision
    response = client.post(work+'/calendar', json=dict(upload, base_revision=head))
    assert response.status_code == 200, response.text
    assert response.json()['changes'] == [change]
    saved = client.get(work).json()['project']['items']['added']
    assert len(saved['actions']) == 4 and len(saved['blocks']) == 1
    assert [a['start_s'] for a in saved['actions'] if a['block_id']] == [60.,85.]


def _two_scans():
    from planner.domain import Action, ScheduleCandidate
    from tests.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=2)
    scans = []
    for goal, start in zip(intent.goals.get_items(), (60., 95.), strict=True):
        goal.windows[0].set({'start_s':60., 'end_s':150.})
        scans.append(Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                            resources=goal.resources, start_s=start, duration_s=goal.duration_s))
    return ScheduleCandidate(name='pair',scenario=intent.scenario,goals=intent.goals,actions=scans)


def test_preview_shows_related_starts_and_distinguishes_blocked_or_displaced_neighbours():
    from aps_app.projects.calendar import preview
    plan = _two_scans()
    def observe():
        before = plan.to_dict()
        service = NS(read_job=lambda *args, **kwargs: (plan, {}))
        result = preview(service,'p','j','owner',branch='work',step=None,action_id='scan-0',
                         changes=[dict(action_id='scan-0',patch={'start_s':95.})],forecast=True)
        assert before == plan.to_dict()
        starts = {s['start_s']:s['forecast'] for s in result['starts']}
        assert starts[60.]['moves'] == []
        return result['group'], starts[95.]
    group, impact = observe()
    assert [row['id'] for row in group] == ['scan-0','scan-1']
    assert any(point['available'] for point in group[1]['points'])
    assert impact['moves'][0]['id'] == 'scan-1'
    assert impact['moves'][0]['start_s'] in (70.,120.)
    assert not impact['risk']
    plan.goals.get('scan-1').windows[0].set({'start_s':95.,'end_s':120.})
    group, impact = observe()
    assert not any(point['available'] for point in group[1]['points'])
    assert impact['risk'] == ['scan-1'] and not impact['moves']
    plan.actions[1].locked = True
    group, impact = observe()
    assert impact['fixed'] == ['scan-1'] and not impact['risk']


def test_compare_pairs_full_plans_by_request_and_keeps_real_losses_separate():
    from aps_app.projects.calendar import compare
    left = _two_scans()
    right = left.clone()
    right.actions[0].start_s += 5.
    right.actions[0].name='new-action-id'
    right.actions[1].goal_id='new-goal'
    right.actions[1].name='added'
    service=NS(read_job=lambda p,job,actor,**kwargs: ({'left':left,'right':right}[job], {}))
    diff=compare(service,'p','left','actor',other_job='right')
    assert (diff['moved'],diff['lost'],diff['added']) == (1,1,1)
    row=next(row for row in diff['rows'] if row['goal']=='scan-0')
    assert (row['before']['start_s'],row['after']['start_s']) == (60.,65.)
    assert row['before']['duration_s'] == 25.
    assert any(row['goal']=='scan-1' and row['after'] is None for row in diff['rows'])
    assert any(row['goal']=='new-goal' and row['before'] is None for row in diff['rows'])


def test_compare_distinguishes_service_operations_from_missing_observation_requests():
    from aps_app.projects.calendar import compare
    from planner.errors import PlannerError
    import pytest
    left = _two_scans()
    left.scenario.provenance['system_program'] = {'system_name':'w','observation_goals':{'target':['scan-0']}}
    right = left.clone()
    right.actions=[]
    service=NS(read_job=lambda p,job,actor,**kwargs: ({'left':left,'right':right}[job], {}))
    diff=compare(service,'p','left','actor',other_job='right')
    assert diff['lost'] == 2 and diff['lost_requests'] == ['target']
    right.scenario.epoch_utc='2027-01-01T00:00:00Z'
    with pytest.raises(PlannerError,match='INPUT_INVALID'):
        compare(service,'p','left','actor',other_job='right')


def test_calendar_impact_follows_explicit_dependencies_and_preserves_preference_scores():
    from aps_app.projects.calendar import preview
    from tests.fixtures.observing_system import preference, order

    plan = _two_scans()
    second = plan.goals.get('scan-1')
    second.resources = plan.actions[1].resources = ['remote']
    plan.scenario.config['constraints'] = [
        order('scan-0','scan-1',soft=True,min_gap_s=5.),
        preference('scan-1','1 / (1 + abs(start - 95))',suitability=True)]
    service = NS(read_job=lambda *args, **kwargs: (plan, {}))
    report = preview(service,'p','j','owner',branch='work',step=None,action_id='scan-0',
                     changes=[dict(action_id='scan-0',patch={'start_s':60.})],forecast=True)
    assert report['related_count']==1
    assert next(point for point in report['group'][1]['points'] if point['start_s']==95.)['suitability']==1.
    assert next(t for t in report['starts'] if t['start_s']==55.)['forecast']['blocked']


def test_calendar_impact_for_a_physically_checked_program_and_repeated_scan():
    from aps_app.projects.calendar import preview
    from tests.fixtures.observing_system import observing_system

    planner,_,world=observing_system()
    evaluation=planner.run_task(world,task='evaluate_experiment_system',repair_limit=0)
    assert evaluation.feasible and evaluation.twin.success
    plan=evaluation.schedule
    first,second=sorted(plan.actions,key=lambda a:a.start_s)
    service=NS(read_job=lambda *args,**kwargs:(plan,{'revision':'base'}),
               read=lambda *args,**kwargs:{'project':{'items':{world.name:world.to_dict()}}})
    options=dict(branch='work',step=None,forecast=True)
    report=preview(service,'p','j','owner',action_id=first.name,changes=[],**options)
    assert report['group'][1]['id']==second.name
    assert report['group'][1]['points']
    change=dict(action_id='repeat',insert={'goal_id':first.goal_id},patch=dict(start_s=first.start_s,duration_s=20.))
    report=preview(service,'p','j','owner',action_id='repeat',changes=[change],**options)
    assert any(row['id']==first.name for row in report['group'])
    trial=next(t for t in report['starts'] if t['start_s']==first.start_s)
    assert first.name in trial['forecast']['risk']


def test_request_progress_uses_all_native_goals_and_exact_execution_keys():
    from aps_app.projects.results.observations import catalogue
    from tests.fixtures.antenna import demo_intent
    intent = demo_intent(scan_count=3)
    intent.scenario.provenance['system_program'] = {'observation_goals': {
        'visit': ['scan-0', 'scan-1'], 'missed': ['scan-2']}}
    world = {'observations': [{'id':'visit','target_id':'star'}, {'id':'missed','target_id':'star'}],
             'components':[{'id':'star','title':'Vega','roles':['target'],'kind':'source'}],
             'model_bindings':[{'component_id':'star','object_id':'source:source-0','input_ref':'model'}]}
    a, b = action('scan-0'), action('scan-1')
    a.target_id, b.target_id, a.start_s = 'source-0', 'source-1', 10.
    a.duration_s = b.duration_s = 25.
    plan = NS(scenario=intent.scenario, goals=intent.goals, actions=[b,a])
    data = catalogue(plan, world, [a, dict(vars(b), start_s=21.)])
    assert [row['goal_id'] for row in data['sessions']] == ['scan-0','scan-1']
    assert [row['executed'] for row in data['sessions']] == [True,False]
    visit, missed = data['requests']
    assert (visit['id'],visit['status'],visit['executed_s']) == ('visit','partial',25.)
    assert missed['status'] == 'unscheduled'
    assert data['sources'][0]['title'] == 'Vega'
    assert 'ra_rad' in data['sources'][0]['models'][0]
    assert data['summary']['completed_requests'] == 0
    assert catalogue(plan, world, [a,b])['summary']['completed_requests'] == 1
    assert catalogue(plan, world, None)['summary']['completed_requests'] is None
