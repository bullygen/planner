"""Saved action actors, drive intervals and logical identity in the calendar API."""
from types import SimpleNamespace as NS
from aps_app.projects.calendar_activities import ActivityProjection, drive_intervals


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
