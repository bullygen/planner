"""Instrument, delivery, uncertainty and calibration boundaries of joint visibility fitting."""
from copy import deepcopy
from types import SimpleNamespace as NS

import numpy as np
import pytest

from planner.domain import EngineProfile, ScenarioSnapshot, SyntheticDataset
from planner.errors import PlannerError
from planner.plugins.science.astrometry.flux.array_flux import ArrayFluxEngine
from planner.plugins.science.astrometry.flux.array_visibility import FORMAT, station_response, substream
from planner.plugins.twin.antenna.station_recording import record


def sky_data():
    src = {'standard':{'role':'calibrator','flux_jy':20.},'target':{'role':'science'}}
    stations = {s:{'instrument':'feed','band':'X','log_gain_std':0.,'phase_std_rad':0.,'clock_std_s':0.,'orbit_std_m':0.}
                for s in ('A','B','C')}
    ids = ['calibrate','observe']
    cfg = {'data_location':'ground','point_sources':src,'participants':stations,'observation_ids':ids,'receiver_id':'centre',
           'delay_model':{},'efficiency':1.,'as_of_s':8.}
    scene = ScenarioSnapshot(name='control',scenario='composed-system',epoch_utc='2014-08-23T08:29:43Z',
        horizon_s=10.,time_quantum_s=1.,profile=EngineProfile(name='science'),config={'science':cfg})
    rows=[{'observation_id':gid,'station_a':a,'station_b':b,'role':src[name]['role'],'target_id':name,
           'frequency_hz':40e9,'polarization':'R','direction_icrf':[1.,0.,0.],'sigma_visibility':2.,
           'visibility_real':flux,'visibility_imag':0.,'available_at_s':8.,'start_s':0.,'end_s':2.,'receiver_id':'centre',
           'receipts':{r:{'status':'DELIVERED','received_at_s':8.} for r in (a,b)}}
          for gid,name,flux in [('calibrate','standard',20.),('observe','target',7.)]
          for a,b in [('A','B'),('A','C'),('B','C')]]
    return SyntheticDataset(name='test',records=rows,schedule_hash='control',scenario=scene,provenance={'format_id':FORMAT})


def test_joint_fit_recovers_point_flux_without_target_truth_and_propagates_thermal_variance():
    data=sky_data()
    result=ArrayFluxEngine().infer(data)
    assert result.inference['status']=='FITTED'
    assert result.metrics['flux_jy']['target']==pytest.approx(7.)
    assert result.metrics['flux_std_jy']['target']==pytest.approx(2/np.sqrt(3))
    assert result.metrics['data_rank']==1


def test_missing_calibrator_or_missing_source_has_no_flux_estimate():
    data=sky_data()
    data.records=[r for r in data.records if r['role']=='science']
    assert ArrayFluxEngine().infer(data).inference['status']=='0182_CALIBRATION_MISSING'
    data.records=[]
    assert ArrayFluxEngine().infer(data).inference['status']=='NO_SCIENCE_DATA'


def test_record_identity_and_processing_cutoff_are_checked():
    data=sky_data()
    data.records.append(deepcopy(data.records[0]))
    with pytest.raises(PlannerError,match='ARRAY_VISIBILITY_DATASET'):
        ArrayFluxEngine().infer(data)
    data.records.pop()
    data.records[0]['available_at_s']=9.
    with pytest.raises(PlannerError,match='ARRAY_VISIBILITY_DATASET'):
        ArrayFluxEngine().infer(data)


def test_station_terms_are_shared_and_cancel_in_closure_phase():
    gains={s:station_response(substream(42,['station',s]).normal(size=6)*[.02,.1,1e-13,1e-4,1e-4,1e-4],
                             40e9,[1.,0.,0.]) for s in ('A','B','C')}
    visibility=lambda a,b:gains[b]*gains[a].conjugate()
    assert np.angle(visibility('A','B')*visibility('B','C')*visibility('C','A'))==pytest.approx(0.,abs=1e-14)
    assert visibility('B','A')==visibility('A','B').conjugate()


def test_ground_writer_admits_only_completed_scans_that_fit_local_storage():
    recorder={'site_id':'centre','band':'X','capacity_bytes':500,'writer_bps':3000.,
        'sample_rate_hz':1000.,'bits_per_sample':2,'streams':1,'representation':'real',
        'correlation_channel':{'frequency_hz':10e9,'bandwidth_hz':400.,'sefd_jy':50.,'polarization':'R'}}
    scene=NS(config={'system_instruments':{'feed':{'observation_contract':{'recorder':recorder}}}})
    def scan(name,start):
        return NS(name=name,goal_id=name,start_s=start,duration_s=2.,kind='science_scan',
                  parameters={'instrument_ids':['feed']},get_end_s=lambda:start+2.)
    receipts,errors=record(scene,[scan('b',5.),scan('a',0.)])
    assert set(receipts)=={'a'} and receipts['a']['feed']['bytes']==500 and receipts['a']['feed']['received_at_s']==2.
    assert errors[0].activity_ids==['b']


def test_calibrator_scale_sets_scientific_flux_and_missing_target_truth_is_supported():
    data=sky_data()
    # Perfectly shared station amplitudes, a high-S/N observed calibration and an unknown target.
    for station in data.scenario.config['science']['participants'].values():
        station['log_gain_std']=.2
    for row in data.records:
        row['visibility_real'] *= 1.25
        row['sigma_visibility'] = .001
    result=ArrayFluxEngine().infer(data)
    assert result.inference['status']=='FITTED'
    assert result.metrics['flux_jy']['target']==pytest.approx(7.,abs=1e-5)
    assert result.metrics['flux_std_jy']['target']>0.


def test_processing_time_is_separate_from_the_arrival_of_the_second_record():
    data=sky_data()
    cfg=data.scenario.config['science']
    cfg.update(as_of_s=10.,processing={'correlation_latency_s':1.,'fit_latency_s':2.,'source':'test clock'})
    for row in data.records:
        row['correlation_ready_s']=9.
    assert ArrayFluxEngine().infer(data).inference == {'status':'PROCESSING_PENDING','result_ready_s':11.}
    cfg['as_of_s']=11.
    fit=ArrayFluxEngine().infer(data)
    assert fit.inference['status']=='FITTED'
    assert fit.inference['last_data_available_s']==8. and fit.inference['result_ready_s']==11.


def test_thermal_flux_fit_agrees_with_independent_inverse_variance_estimator_across_seeds():
    data=sky_data()
    rng=np.random.default_rng(1973)
    for _ in range(32):
        sample=[]
        for r in data.records:
            true_flux=20. if r['role']=='calibrator' else 7.
            r['visibility_real'], r['visibility_imag'] = (rng.normal([true_flux,0.],2.)).tolist()
            if r['role']=='science':
                sample.append(r['visibility_real'])
        result=ArrayFluxEngine().infer(data)
        assert result.metrics['flux_jy']['target']==pytest.approx(np.mean(sample),abs=1e-6)
        assert result.metrics['flux_std_jy']['target']==pytest.approx(2/np.sqrt(3),abs=1e-6)


@pytest.mark.parametrize('bad_ref', ['B', '', []])
def test_spacecraft_requires_distinct_execution_input_refs(bad_ref):
    data = sky_data()
    data.scenario.config['science']['participants']['A']['input_ref'] = bad_ref
    with pytest.raises(PlannerError, match='ARRAY_STATION_CONFIG'):
        ArrayFluxEngine().infer(data)
