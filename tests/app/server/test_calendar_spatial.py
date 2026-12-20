"""Geography reads immutable time-stamped coordinates and reuses the installed frame transform."""
from types import SimpleNamespace

import erfa
import numpy as np
import pytest

from planner.physics.telemetry.spatial import geography, orbit_track
from planner.physics.telemetry import position_series
from planner.physics.astrometry.geometry import times


def plan():
    xyz=erfa.gd2gc(1,np.deg2rad(47.2),np.deg2rad(-19.3),710.).tolist()
    scene=SimpleNamespace(epoch_utc='2014-08-23T08:29:43Z',time_scale='UTC',config={
        'stations':[{'station_id':'A','name':'Antenna','ecef_m':xyz},{'station_id':'unknown','ecef_m':[0,0,0]}],
        'eop':{'xp_rad':1.1e-6,'yp_rad':-2.e-6,'dut1_s':.14}})
    return SimpleNamespace(snapshot=scene,actions=[SimpleNamespace(name='first',start_s=3.,duration_s=2.,resources=['A'])])


def test_station_roundtrip_and_end_boundary():
    p=plan()
    during=geography(p,4.,'A')
    station,=during['stations']
    assert [station['lon_deg'],station['lat_deg'],station['height_m']]==pytest.approx([47.2,-19.3,710.])
    assert station['active']==['first'] and during['visits'][0]['start_s']==3
    assert geography(p,5.,'A')['stations'][0]['active']==[]


def test_orbit_raw_samples_gcrf_to_itrs_keep_epoch_and_gaps():
    p=plan()
    spec={'object_id':'dish','frame':'GCRF','unit':'km','fields':['x','y','z'],'max_gap_s':1}
    result=orbit_track([{'time_s':t,'x':7200.+t,'y':1.,'z':-3.} for t in (0.,1.,4.,5.)],spec,p,0.,5.,3.8,limit=1)
    assert result['cursor_sample_s']==4.
    samples=result['samples']
    assert [s['t'] for s in samples]==[0.,4.,5.]
    assert samples[0]['segment']!=samples[1]['segment'] and samples[1]['segment']==samples[2]['segment']
    for s in samples:
        t=times(p.snapshot.epoch_utc,s['t'],.14)
        rc2i=erfa.c2i06a(t.tt.jd1,t.tt.jd2)
        polar=erfa.pom00(1.1e-6,-2e-6,erfa.sp00(t.tt.jd1,t.tt.jd2))
        reference=erfa.c2tcio(rc2i,erfa.era00(t.ut1.jd1,t.ut1.jd2),polar) @ (np.array([7200+s['t'],1.,-3.])*1000)
        np.testing.assert_allclose(s['xyz'],reference,rtol=0,atol=1e-7)
    assert orbit_track([],spec,p,0,5,1)['samples']==[]


def test_incompatible_providers_have_no_guessed_orbit():
    p=plan()
    twin=SimpleNamespace(provenance={},telemetry_units={'x':'m','y':'m','z':'m'})
    assert position_series(twin,p.snapshot) is None
    spec={'fields':['x','y','z'],'object_id':'instrument','center':'Earth','frame':'ITRS','epoch_utc':p.snapshot.epoch_utc}
    twin.provenance['position_series']=spec
    assert position_series(twin,p.snapshot)['unit']=='m'
    for field,bad in [('center','Sun'),('frame','ICRF'),('epoch_utc','2000-01-01T00:00:00Z')]:
        twin.provenance['position_series']={**spec,field:bad}
        assert position_series(twin,p.snapshot) is None
    twin.provenance['position_series']=spec;twin.telemetry_units['z']='km'
    assert position_series(twin,p.snapshot) is None


@pytest.mark.parametrize('release', ['v0.2.0', 'v0.2.3'])
def test_soap_orbit_keeps_release_provenance(release):
    provenance = {'soap_result': {'simulator': 'soap', 'release': release, 'format_id': 'simulator-result-1.0'}}
    twin = SimpleNamespace(provenance=provenance, telemetry_units={f'coord_{axis}': 'km' for axis in 'xyz'})
    assert position_series(twin, plan().snapshot)['provider'] == f'SOAP {release}'
