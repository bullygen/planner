"""Independent geometric controls for a complete, unobscured solar disk on the native output grid."""
from types import SimpleNamespace as NS
import math

import numpy as np
from astropy.coordinates import get_body_barycentric
from astropy.time import Time
from scipy.spatial.transform import Rotation

from planner.physics.spacecraft.orientation import attitude_for_target
from planner.plugins.science.spacecraft.coverage.solar_disk import SolarDiskTrace


def view(*, sunward=True, tilt=0., times=(0.,1.,2.)):
    epoch='2014-08-23T08:29:43Z'
    t=Time(epoch)
    sun=(get_body_barycentric('sun',t,ephemeris='builtin')-get_body_barycentric('earth',t,ephemeris='builtin')).xyz.to_value('m')
    xyz=(1 if sunward else -1)*7e6*sun/np.linalg.norm(sun)
    body=Rotation.from_quat(attitude_for_target(sun-xyz,[1.,0.,0.],[0.,0.,1.],0.),scalar_first=True)
    # Put the sensor 90 deg off the main telescope. Only the composed rotation should point at the Sun.
    mount=Rotation.from_euler('z',90,degrees=True)
    attitude=(body*Rotation.from_euler('z',tilt,degrees=True)*mount.inv()).as_quat(scalar_first=True)
    rows=[{'time_s':v,'table':'ephemeris',**dict(zip(('coord_x','coord_y','coord_z'),xyz/1000)),
           **dict(zip(('quat_w','quat_x','quat_y','quat_z'),attitude))} for v in times]
    scene=NS(epoch_utc=epoch,config={'eop':{'dut1_s':0.},'soap_payload':{'simulation':{'output_step':1.}},
        'system_instruments':{'off-axis':{'mount':{'quaternion_wxyz':mount.as_quat(scalar_first=True)}}}})
    return SolarDiskTrace(NS(schedule=NS(scenario=scene),telemetry=rows,telemetry_units={
        'time_s':'s','coord_x':'km','coord_y':'km','coord_z':'km'}),{'instrument_id':'off-axis','half_field_rad':math.radians(1.)})


def test_disk_and_earth_limb_are_independent_of_the_main_telescope_axis():
    a=view().assessment([[0,2]])
    assert a['status']=='VISIBLE' and a['samples']==3 and a['field_margin_rad']>0 and a['earth_limb_margin_rad']>0
    eclipse=view(sunward=False).assessment([[0,2]])
    assert eclipse['status']=='UNUSABLE' and eclipse['earth_limb_margin_rad']<0 and eclipse['field_margin_rad']>0
    off=view(tilt=2.).assessment([[0,2]])
    assert off['status']=='UNUSABLE' and off['field_margin_rad']<0 and off['earth_limb_margin_rad']>0


def test_missing_ephemeris_inside_an_exposure_does_not_confirm_visibility():
    assert view(times=(0.,2.)).assessment([[0.,2.]])=={'status':'UNKNOWN','reason':'native_coverage'}
