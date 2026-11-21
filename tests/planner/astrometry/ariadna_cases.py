"""Short native controls with inputs from the pinned upstream CFX example."""
from copy import deepcopy
import math
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from planner.domain import Action, ScheduleCandidate
from tests.planner.fixtures.antenna import demo_intent


def scientific_intent(scan_count=1):
    pytest.importorskip('ariadna')
    data = pytest.importorskip('ariadna_data')
    ephemeris = Path(os.environ.get('ARIADNA_EPHEMERIS',
        Path(__file__).resolve().parents[3] / 'build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t'))
    if not ephemeris.is_file():
        pytest.skip('Full native control requires the JPL DE440t data file')
    intent = demo_intent(scan_count=scan_count)
    scene = intent.scenario
    scene.epoch_utc = '2014-04-23T13:00:00Z'
    scene.profile.observation, scene.profile.science = 'eop', 'fisher'
    sources = scene.config['sources']
    sources[0].update(ra_rad=math.radians(137.2920483250), dec_rad=math.radians(1.3598938083))
    scene.config['sources'] = sources[:1]
    for goal in intent.goals.get_items():
        goal.target_id = sources[0]['source_id']
    inputs = [
        ('BADARY', [-838200.93240,3865751.56640,4987670.90800], [-.026960,-.001420,-.003500], -.004, 54466., 'AZEL'),
        ('KALYAZIN', [2731190.44500,2126198.27900,5339535.64500], [0.,0.,0.], 0., 51544.5, 'AZEL'),
        ('HARTRAO', [5085442.77120,2668263.70380,-2768696.82940], [-.001100,.019500,.016210], 6.692, 54466., 'EQUA'),
    ]
    parameters = {}
    for station, (name,xyz,velocity,axis,epoch,mount) in zip(scene.config['stations'], inputs, strict=True):
        station['ecef_m'] = xyz
        station['clock_noise'] = {'random_walk_s2_per_s': 1e-26, 'integrated_walk_s2_per_s3': 1e-33}
        station['wet_turbulence'] = {'cn_m_minus_one_third':1e-7, 'height_m':1000.,
                                    'wind_enu_m_s':[5.,0.,0.], 'quadrature_order':16}
        parameters[station['station_id']] = {'name':name, 'velocity_m_per_year':velocity,
            'coordinate_epoch_mjd':epoch, 'axis_offset_m':axis, 'mount':mount}
    scales = [1e-8,1e-8,1e-4,1e-10,1e-10,1e-13,1e-13,.01,.01,.01]
    scene.config['science'] = {'parameter_scales':scales,'true_parameter_offsets':[0.]*10,'delay_sigma_ps':20.,
        'prior_covariance_scaled':np.diag([1e4]*3+[100.]*4+[1.]*3).tolist(),
        'delay_model':{'engine':'ariadna', 'ephemeris_path':str(ephemeris),
            'eop_path':str(data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'),
            'stations':parameters,'block_s':30.,'degree':5,'sample_s':6.,
            'derivative_steps':{'xp_rad':1e-7,'yp_rad':1e-7,'ut1_s':.1}}}
    scene.config['objectives'] = [{'name':'sigma_ut1','source':'science','metric':'sigma_ut1_s','direction':'min','unit':'s'}]
    return intent


def execution():
    intent = scientific_intent()
    goal = intent.goals.get_items()[0]
    action = Action(name='scan', goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
        resources=deepcopy(goal.resources), start_s=60., duration_s=25.)
    schedule = ScheduleCandidate(name='native-input-control', scenario=intent.scenario, goals=intent.goals, actions=[action])
    return SimpleNamespace(name='ariadna-control', schedule=schedule, executed_actions=[action], telemetry=[])

__test__ = False
