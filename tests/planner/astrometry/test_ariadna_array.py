"""Полная внешняя ARIADNA; орбитальные входы явно синтетические, не SOAP-приёмка."""
from copy import deepcopy

import pytest
from tests.planner.interferometry.svlbi_cases import scientific_execution

from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna import PolynomialResult
from planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
from planner.plugins.science.astrometry.ariadna_cfx import instant
from planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram


def inputs(*, ground=True):
    first = scientific_execution(station_count=2)
    if not ground:
        first.schedule.scenario.config['stations'] = []
        first.schedule.scenario.config['science']['delay_model']['stations'] = {}
    second = first.clone()
    second.name = 'second-synthetic-orbit'
    for row in second.telemetry:
        row['coord_y'] += 1000. + row['time_s']*.02
        row['vel_y'] += .02
    return first, second


def prepared(execution):
    return AriadnaSpaceProgram(execution,[a for a in execution.executed_actions if a.kind == 'science_scan'])


@pytest.fixture(scope='module',params=[True,False],ids=['with-ground','space-only'])
def native_array(request):
    first,second = inputs(ground=request.param)
    array = AriadnaArrayProgram({'probe-a':prepared(first),'probe-b':prepared(second)})
    # Перехват лишь сохраняет реальные ответы; все коэффициенты считает внешний C++.
    from planner.plugins.science.spacecraft import ariadna_orbit
    compute = ariadna_orbit.compute_polynomials
    captured = []
    def record(**kwargs):
        result = compute(**kwargs)
        captured.append(result)
        return result
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ariadna_orbit,'compute_polynomials',record)
        result = array.calculate()
    action = next(a for a in first.executed_actions if a.kind == 'science_scan')
    return array,result,captured,action


def test_each_orbit_uses_one_complete_native_call_and_retains_its_coefficients(native_array):
    array,result,calls,_ = native_array
    assert len(calls)==2
    assert result.stations['probe-a']==calls[0].stations['RASTRON']
    assert result.stations['probe-b']==calls[1].stations['RASTRON']
    assert result.stations['probe-a']!=result.stations['probe-b']
    assert calls[0].provenance['inputs']['cfx']['sha256']==calls[1].provenance['inputs']['cfx']['sha256']
    assert calls[0].provenance['inputs']['orbit']['sha256']!=calls[1].provenance['inputs']['orbit']['sha256']
    assert set(result.stations)=={'probe-a','probe-b',*array.ground_names}
    for key,native in array.ground_names.items():
        assert result.stations[key]==calls[0].stations[native]==calls[1].stations[native]
    assert all(not entry['orbit_coverage']['extrapolation'] for entry in result.provenance['native_calls'].values())


def test_space_space_baseline_uses_same_reference_time_and_reverses_sign(native_array):
    array,result,calls,action = native_array
    time = action.start_s+action.duration_s/2
    mjd,utc,*_ = instant(array.epoch,time)
    source = array.source_names[action.target_id]
    left,right = [call.sample('RASTRON',source,mjd=mjd,utc=utc) for call in calls]
    forward = array.baseline(result,action.target_id,'probe-a','probe-b',time)
    reverse = array.baseline(result,action.target_id,'probe-b','probe-a',time)
    assert forward == {key:right[key]-left[key] for key in left}
    assert forward == {key:-value for key,value in reverse.items()}
    assert any(abs(value)>0 for value in forward.values())
    if array.ground_names:
        ground = next(iter(array.ground_names))
        ag = array.baseline(result,action.target_id,'probe-a',ground,time)
        bg = array.baseline(result,action.target_id,'probe-b',ground,time)
        for key in forward:
            assert forward[key]+bg[key]==pytest.approx(ag[key],abs=1e-12)


def test_saved_result_requires_its_own_input_identity(native_array):
    array,result,_,action = native_array
    restored=PolynomialResult(deepcopy(result.stations),deepcopy(result.provenance))
    assert array.baseline(restored,action.target_id,'probe-a','probe-b',action.start_s)
    restored.provenance['clock_anchor']='different'
    with pytest.raises(PlannerError,match='DELAY_MODEL_ARRAY_RESULT'):
        array.baseline(restored,action.target_id,'probe-a','probe-b',action.start_s)


@pytest.mark.parametrize('change',['time','source','ground','settings'])
def test_mismatched_contexts_are_rejected_before_any_native_call(change,monkeypatch):
    first,second = inputs()
    if change=='time':
        for action in second.executed_actions:action.start_s+=1.
    elif change=='source':
        second.schedule.scenario.config['sources'][0]['ra_rad']+=.01
    elif change=='ground':
        second.schedule.scenario.config['stations'][0]['ecef_m'][0]+=1.
    else:
        second.schedule.scenario.config['science']['delay_model']['tropo']=False
    from planner.plugins.science.spacecraft import ariadna_orbit
    monkeypatch.setattr(ariadna_orbit,'compute_polynomials',lambda **kwargs:pytest.fail('Invalid common context reached native'))
    with pytest.raises(PlannerError,match='DELAY_MODEL_ARRAY_CONTEXT'):
        AriadnaArrayProgram({'probe-a':prepared(first),'probe-b':prepared(second)})


def test_all_mixed_baselines_include_ground_ground_and_close(native_array):
    from itertools import combinations
    array,result,calls,action=native_array
    if not array.ground_names:
        assert len(array.programs)==2
        return
    t=action.start_s+action.duration_s/2
    mjd,utc,*_=instant(array.epoch,t)
    name=array.source_names[action.target_id]
    station_values={k:call.sample('RASTRON',name,mjd=mjd,utc=utc) for k,call in zip(array.programs,calls,strict=True)}
    station_values.update({k:calls[0].sample(alias,name,mjd=mjd,utc=utc) for k,alias in array.ground_names.items()})
    assert len(array.ground_names)==2
    pairs={}
    for a,b in combinations(station_values,2):
        value=array.baseline(result,action.target_id,a,b,t)
        assert value=={k:station_values[b][k]-v for k,v in station_values[a].items()}
        pairs[a,b]=value
    assert len(pairs)==6
    for a,b,c in combinations(station_values,3):
        for key in ('delay_s','u_s','v_s','w_s'):
            assert pairs[a,b][key]+pairs[b,c][key]==pytest.approx(pairs[a,c][key],abs=1e-12)


def test_two_spacecraft_example_offers_every_start_with_complete_delay_samples():
    from pathlib import Path
    from runpy import run_path
    from planner.physics.astrometry.ariadna_sampling import orbit_sampling_offsets

    entry = Path(__file__).resolve().parents[3] / 'tutorials/spacecraft/14_space_space_delays.py'
    planner, world = run_path(str(entry))['make_experiment']()
    with planner:
        intent = planner.prepare(world)
    goal, = intent.goals.get_items()
    clock = intent.scenario
    left, right = orbit_sampling_offsets(goal.duration_s, 0.2, 0.1)
    starts = [i * clock.time_quantum_s for i in range(int(clock.horizon_s / clock.time_quantum_s) + 1)
              if i * clock.time_quantum_s + goal.duration_s <= clock.horizon_s]
    expected = [t for t in starts if t + left >= 0 and t + right <= clock.horizon_s]
    available = [t for t in starts if not goal.windows or any(
        w.start_s <= t and t + goal.duration_s <= w.end_s for w in goal.windows)]
    assert len(expected) > 1 and available == expected
