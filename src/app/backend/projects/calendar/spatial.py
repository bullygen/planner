"""Serve the spatial data of a published simulation within the requested time window."""

import math

from planner.errors import PlannerError
from planner.physics.telemetry import position_series
from planner.physics.telemetry.spatial import geography, orbit_track


def spatial_view(plan, source, *, layer, t, start, end, resource, project, publications, job, output, step, store):
    from aps_app.projects.calendar.series import channels,saved_rows
    start=0. if start is None else start
    end=plan.scenario.horizon_s if end is None else end
    t=start if t is None else t
    if not all(math.isfinite(v) for v in (start,end,t)) or not 0<=start<end or end>plan.scenario.horizon_s+1e-7 or not 0<=t<=plan.scenario.horizon_s:
        raise PlannerError('PAGE_INVALID','Проверьте время и границы видимого интервала')
    if layer=='map':
        return {**geography(plan,t,resource),'source':source}
    tracks=[]
    for _,_,entity,owner,field in channels(project,publications,job,output,plan,step,participants=True):
        if field=='telemetry' and (spec:=position_series(entity,plan.scenario)):
            track=orbit_track(saved_rows(store,project.name,owner,field),spec,plan,start,end,t)
            tracks.append({**track,'output':entity.name})
    return {'tracks':tracks,'source':source,'time_s':t,'epoch_utc':plan.scenario.epoch_utc}
