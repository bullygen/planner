"""Serve the spatial data of a published simulation within the requested time window."""

import math

from planner.errors import PlannerError
from planner.physics.telemetry import position_series
from planner.physics.telemetry.spatial import geography, orbit_track, station_rows
from planner.runtime.telemetry.schedule_activities import ActivityProjection


def spatial_view(plan, source, *, layer, t, start, end, resource, project, publications, job, output, step, store, world=None):
    from aps_app.projects.calendar.series import channels,saved_rows
    start=0. if start is None else start
    end=plan.scenario.horizon_s if end is None else end
    t=start if t is None else t
    if not all(math.isfinite(v) for v in (start,end,t)) or not 0<=start<end or end>plan.scenario.horizon_s+1e-7 or not 0<=t<=plan.scenario.horizon_s:
        raise PlannerError('PAGE_INVALID','Проверьте время и границы видимого интервала')
    stations=list(station_rows(plan))
    if layer=='map' and (stations or not world):
        return {**geography(plan,t,resource),'source':source}
    tracks=[]
    for _,_,entity,owner,field in channels(project,publications,job,output,plan,step,participants=True):
        if field!='telemetry':
            continue
        native=entity.schedule
        if layer=='map':
            roles=ActivityProjection(native,world)
            for station in station_rows(native):
                key=roles.stations[station['station_id']]
                stations.append({**station,'station_id':key,'name':roles.labels[key]})
        elif spec:=position_series(entity,plan.scenario):
            # The participant owns Earth orientation, telescope axes and ground links.
            track=orbit_track(saved_rows(store,project.name,owner,field),spec,native,start,end,t)
            roles=ActivityProjection(native,world)
            key=roles.plan_resource_id(track['object'])
            tracks.append({**track,'output':entity.name,'title':roles.labels.get(key)})
    if layer=='map':
        return {**geography(plan,t,resource,stations=stations),'source':source}
    return {'tracks':tracks,'source':source,'time_s':t,'epoch_utc':plan.scenario.epoch_utc}
