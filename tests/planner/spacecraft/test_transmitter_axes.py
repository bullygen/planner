"""Relative transmitter pointing is checked on native time samples, including missed contacts."""
from types import SimpleNamespace

import pytest

from planner.domain import Action
from planner.physics.spacecraft.orientation import virk_geometry_batch
from planner.plugins.twin.spacecraft.radio.transmitter_axes import tracker_trace


@pytest.mark.parametrize(('horizon', 'last_sample'), [(3, 3), (2, 2), (3, 2)])
def test_fixed_body_can_miss_a_contact_if_the_transmitter_cannot_turn_in_time(horizon, last_sample):
    epoch = '2014-08-23T08:29:43Z'
    mount = {'mount_to_body_matrix': [[1,0,0],[0,1,0],[0,0,1]], 'az_limits_deg':[-360.,360.],
        'el_limits_deg':[-90.,90.], 'ground_min_elevation_deg':0., 'beam_deg':2.,
        'attitude_knowledge_deg':0.01, 'rate_knowledge_deg_s':0.001}
    station = [6378137., 0., 0.]
    position = [-81992508.,284161026.,-51280062.]
    view, = virk_geometry_batch([[1.,0.,0.,0.]], [position], station, epoch, [0.], (0.,0.,0.), mount)
    az, el = min(view['mount_solutions_deg'],key=lambda point:abs(point[0]))
    mount['axis_drive'] = {'initial_deg':[az-12.,el], 'max_speed_deg_s':[.1,.1],
                           'acceleration_deg_s2':[.1,.1], 'prepoint_s':2., 'source':'test'}
    link = {'channel_id':'a', 'station_id':'station', 'station_ecef_m':station,'mount':mount}
    action = Action(name='contact',goal_id='contact',target_id='station',kind='downlink_a',start_s=2.,
                    duration_s=1.,resources=['radio'],parameters={'ground_links':[link]})
    rows = [{'time_s':float(t),'quat_w':1.,'quat_x':0.,'quat_y':0.,'quat_z':0.,
             **{'coord_'+axis:value/1000 for axis,value in zip('xyz',position)}} for t in range(last_sample+1)]
    snapshot = SimpleNamespace(epoch_utc=epoch, horizon_s=horizon)
    errors = tracker_trace(SimpleNamespace(actions=[action],snapshot=snapshot),rows,(0.,0.,0.))
    expected = [('0737_MOUNT_BEAM_MISSED', [float(t), float(t)]) for t in range(2, last_sample+1)]
    if last_sample < horizon:
        assert errors[-1].severity == 'unknown'
        expected.append(('0739_MOUNT_COVERAGE_MISSING', [2., 2.]))
    assert [(v.code, v.time_range) for v in errors] == expected
    points = [row['transmitter_axes'][0] for row in rows]
    assert points[0]['az_deg'] < points[-1]['az_deg'] < az
    assert all(abs(point['az_mean_rate_deg_s']) <= .10000001 for point in points[1:])


def test_beam_edge_includes_orientation_uncertainty_and_requires_drive(monkeypatch):
    from planner.plugins.twin.spacecraft.radio import transmitter_axes
    mount = dict(beam_deg=2., attitude_knowledge_deg=1., az_limits_deg=[-180., 180.], el_limits_deg=[-90., 90.],
                 axis_drive=dict(initial_deg=[0.,0.], max_speed_deg_s=[1.,1.], acceleration_deg_s2=[1.,1.],
                                 prepoint_s=0., source='boundary'))
    link = dict(channel_id='a', station_id='station', station_ecef_m=[6378137.,0.,0.], mount=mount)
    action = Action(name='send', goal_id='send', target_id='station', kind='downlink_a', start_s=0.,
                    duration_s=1., resources=['radio'], parameters={'ground_links':[link]})
    plan = SimpleNamespace(actions=[action], snapshot=SimpleNamespace(horizon_s=1., epoch_utc='2014-08-23T08:29:43Z'))
    rows = [dict(time_s=t, quat_w=1., quat_x=0., quat_y=0., quat_z=0., coord_x=1., coord_y=0., coord_z=0.) for t in (0.,1.)]
    view = dict(direction_mount=[1.,0.,0.], mount_solutions_deg=[(0.,0.)])
    monkeypatch.setattr(transmitter_axes, 'virk_geometry_batch', lambda *args: [view,view])
    def check():
        return tracker_trace(plan, rows, (0.,0.,0.))
    assert not check()
    mount = action.parameters['ground_links'][0]['mount']
    mount['attitude_knowledge_deg'] += .0001
    from planner.plugins.twin.spacecraft.spacecraft_trace_contract import violation_affects_observation
    missed = check()
    assert {v.code for v in missed} == {'0737_MOUNT_BEAM_MISSED'}
    assert violation_affects_observation(missed[0], action)
    assert not violation_affects_observation(missed[0], SimpleNamespace(name='observe', start_s=0., get_end_s=lambda: 1.))
    del mount['axis_drive']
    error, = check()
    assert error.code == '0742_MOUNT_DYNAMICS_UNKNOWN' and error.severity == 'unknown'
