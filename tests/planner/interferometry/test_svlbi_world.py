"""The public bind/compile graph carries the user's receiver, target and time edits to L2."""
from pathlib import Path
import runpy

import pytest
from msb_arch.errors import HandlerError

from planner import MissionPlanner
from planner.domain import MissionProject


def test_world_controls_scan_and_requires_both_feeds(tmp_path):
    example = runpy.run_path(str(Path('tutorials/scenarios/11_svlbi_image_example.py')))
    # Only binding and preparation run here; no external ephemeris is consumed.
    ephemeris, eop = tmp_path/'ephemeris', tmp_path/'eop'
    ephemeris.touch()
    eop.touch()
    intent = example['make_intent'](ephemeris, eop, scan_count=4, gap_s=35, station_count=3)
    world = example['make_world'](intent)
    request = world.data['observations'][0]
    ground = next(m for m in world.data['mounts'] if m['carrier_id'].startswith('station:'))
    assert ground['instrument_id'] in request['instrument_ids'] and ground['carrier_id'] not in request['instrument_ids']
    request['duration_s'] = 8.
    request['target_id'] = 'synthetic-calibrator'
    project = MissionProject(name='edited-array')
    project.add_item(intent)
    project.add_item(world)
    with MissionPlanner(project) as planner:
        binding = planner.run_task(world, task='bind_experiment_system')
        compiled = planner.run_task(binding, task='compile_experiment_system')
        goal = compiled.goals.get(request['id'])
        assert (goal.duration_s, goal.target_id) == (8., 'synthetic-calibrator')
        assert ground['carrier_id'] in goal.resources
        assert goal.parameters['ground_station_ids'] == [ground['carrier_id'].removeprefix('station:')]
        assert intent.goals.get(request['id']).duration_s == 10.
        invalid = world.clone()
        invalid.name = 'one-receiver'
        invalid.data['observations'][0]['instrument_ids'] = ['space-GP3']
        project.add_item(invalid)
        binding = planner.run_task(invalid, task='bind_experiment_system')
        with pytest.raises(HandlerError, match='SYSTEM_PROGRAM_INSTRUMENT_COMBINATION'):
            planner.run_task(binding, task='compile_experiment_system')


def test_joint_ground_drive_rejects_unreachable_scan_and_records_signed_rates(tmp_path):
    from planner.domain import Action, ScheduleCandidate
    from planner.plugins.twin.antenna.ground_drive import ground_drive_trace
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    driver = AntennaTwin()

    ephemeris=tmp_path/'test.bsp'
    ephemeris.touch()
    eop=tmp_path/'test.eop'
    eop.touch()
    sample=runpy.run_path(str(Path('tutorials/scenarios/11_svlbi_image_example.py')))
    intent=sample['make_intent'](ephemeris,eop,scan_count=1)
    goal=next(g for g in intent.goals.get_items() if g.kind=='science_scan')
    # The source leaves scan placement to GDS. This fixed plan tests the drive from its park position.
    assert not goal.windows
    action=Action(name=goal.name,goal_id=goal.name,target_id=goal.target_id,kind=goal.kind,
                  start_s=150.,duration_s=goal.duration_s,
                  resources=goal.resources,parameters=goal.parameters)
    plan=ScheduleCandidate(name='fixed',scenario=intent.scenario,goals=intent.goals,actions=[action])
    errors,rows,states,done=ground_drive_trace(plan,driver)
    assert not errors and done=={action.name} and set(states)=={'HART15M'}
    rates=rows[0]['axis_samples']
    assert rates[0]['time_s']==0 and rates[-1]['time_s']==action.get_end_s()
    assert max(abs(r['az_rate_deg_s']) for r in rates)==pytest.approx(2.)
    assert min(r['el_rate_deg_s'] for r in rates)<-.1
    plan.actions[0].start_s=1.
    errors,rows,_,done=ground_drive_trace(plan,driver)
    assert {e.code for e in errors}=={'1213_SLEW_TOO_LONG'} and not rows and not done
