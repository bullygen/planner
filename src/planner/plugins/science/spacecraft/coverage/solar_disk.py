"""Sampled visibility of the full solar disk in a mounted instrument's field."""

import numpy as np
from astropy.constants import R_earth, R_sun
from astropy.coordinates import get_body_barycentric
from scipy.spatial.transform import Rotation

from planner.errors import PlannerError
from planner.physics.astrometry.geometry import times_array
from planner.ports.runtime_budget import check_budget


class SolarDiskTrace:
    """Evaluate line of sight from saved SOAP positions and actual body attitudes."""
    def __init__(self, execution, geometry):
        scene=execution.schedule.scenario
        self.step=scene.config['soap_payload']['simulation']['output_step']
        instrument=scene.config.get('system_instruments',{}).get(geometry['instrument_id'],{})
        try:
            axis=Rotation.from_quat(instrument['mount']['quaternion_wxyz'], scalar_first=True).apply([1.,0.,0.])
        except (KeyError,ValueError) as error:
            raise PlannerError('SOLAR_MOUNT_REQUIRED','Нужно закреплённое крепление солнечного датчика') from error
        self.field=geometry['half_field_rad']
        units=execution.telemetry_units
        if any(units.get('coord_'+k)!='km' for k in 'xyz') or units.get('time_s')!='s':
            raise PlannerError('SOLAR_POINTING_UNITS','Положения SOAP должны иметь единицы km, время — s')
        samples=[r for r in execution.telemetry if r.get('table')=='ephemeris']
        self.t=np.array([r['time_s'] for r in samples])
        if not np.isfinite(self.t).all() or np.any(np.diff(self.t)<=0):
            raise PlannerError('SOLAR_POINTING_INVALID','Времена эфемериды должны быть конечными и возрастать')
        self.offsets,self.clearance=[],[]
        for i in range(0,len(samples),4096):
            batch=samples[i:i+4096]
            check_budget()
            xyz=np.array([[r['coord_'+k] for k in 'xyz'] for r in batch])*1000.
            q=np.array([[r['quat_'+k] for k in 'wxyz'] for r in batch])
            if not np.isfinite(xyz).all() or not np.isfinite(q).all() or not np.allclose(np.linalg.norm(q,axis=1),1.,atol=1e-3,rtol=0):
                raise PlannerError('SOLAR_POINTING_INVALID','Требуются конечное положение и единичный кватернион SOAP')
            instant=times_array(scene.epoch_utc,self.t[i:i+len(batch)],scene.config['eop']['dut1_s'])
            sun=(get_body_barycentric('sun',instant,ephemeris='builtin')-get_body_barycentric('earth',instant,ephemeris='builtin')).xyz.to_value('m').T-xyz
            distance=np.linalg.norm(sun,axis=1)
            earth_distance=np.linalg.norm(xyz,axis=1)
            if np.any(distance<=R_sun.value) or np.any(earth_distance<=R_earth.value):
                raise PlannerError('SOLAR_POINTING_INVALID','Геометрия требует наблюдателя вне Земли и Солнца')
            rays=sun/distance[:,None]
            radius=np.arcsin(R_sun.value/distance)
            pointing=Rotation.from_quat(q,scalar_first=True).apply(axis)
            error=np.arccos(np.clip(np.sum(rays*pointing,axis=1),-1.,1.))
            separation=np.arccos(np.clip(np.sum(rays*(-xyz/earth_distance[:,None]),axis=1),-1.,1.))
            self.offsets.extend((error+radius).tolist())
            margin=separation-radius-np.arcsin(R_earth.value/earth_distance)
            self.clearance.extend(float(v) if foreground else None for v,foreground in zip(margin,earth_distance<distance))

    def assessment(self, intervals):
        ids=[]
        for begin,end in intervals:
            lo,hi=np.searchsorted(self.t,begin,'left'),np.searchsorted(self.t,end,'right')
            t=self.t[lo:hi]
            if (len(t)<2 or abs(t[0]-begin)>1e-6 or abs(t[-1]-end)>1e-6 or
                    np.any(np.diff(t)>self.step+1e-6) or np.any(np.diff(t)<=0)):
                return {'status':'UNKNOWN','reason':'native_coverage'}
            ids.extend(range(lo,hi))
        if not ids:
            return {'status':'UNUSABLE','reason':'no_exposure'}
        field_margin=self.field-max(self.offsets[i] for i in ids)
        earth_margin=min((self.clearance[i] for i in ids if self.clearance[i] is not None),default=None)
        visible=field_margin>=0 and (earth_margin is None or earth_margin>=0)
        return {'status':'VISIBLE' if visible else 'UNUSABLE',
                'field_margin_rad':field_margin,'earth_limb_margin_rad':earth_margin,'samples':len(ids)}
