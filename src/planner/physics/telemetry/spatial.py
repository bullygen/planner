"""Project saved terrestrial stations and orbital samples at the recorded epoch."""

import math
from bisect import bisect_left


def _vector(value):
    return (isinstance(value,(list,tuple)) and len(value)==3
            and all(type(x) in (int,float) and math.isfinite(x) for x in value)
            and any(value))


def station_rows(plan):
    """Only catalogued Earth-fixed stations in the published snapshot."""
    config=plan.snapshot.config
    rows=config.get('stations')
    if not isinstance(rows,list):
        return
    for row in rows:
        if isinstance(row,dict) and isinstance(row.get('station_id'),str) and _vector(row.get('ecef_m')):
            yield row


def geographic_zones(plan):
    """Explicit RFC 7946 polygon features; discard external properties and other CRSs."""
    data=plan.snapshot.config.get('geographic_zones')
    features=[]
    if isinstance(data,dict) and data.get('type')=='FeatureCollection' and 'crs' not in data:
        for item in data.get('features') or []:
            if not isinstance(item,dict) or item.get('type')!='Feature':
                continue
            geom=item.get('geometry') or {}
            if not isinstance(geom,dict) or geom.get('type') not in ('Polygon','MultiPolygon'):
                continue
            coords=geom.get('coordinates')
            polygons=[coords] if geom['type']=='Polygon' else coords
            if not isinstance(polygons,list) or not polygons:
                continue
            def valid_ring(ring):
                return (isinstance(ring,list) and len(ring)>=4 and ring[0]==ring[-1] and all(
                    isinstance(p,list) and len(p)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in p)
                    and abs(p[0])<=180 and abs(p[1])<=90 for p in ring))
            if all(isinstance(poly,list) and poly and all(valid_ring(r) for r in poly) for poly in polygons):
                props=item.get('properties')
                name=props.get('name') if isinstance(props,dict) else None
                features.append({'type':'Feature','geometry':{'type':geom['type'],'coordinates':coords},
                                 'properties':{'name':name} if isinstance(name,str) else {}})
    return {'type':'FeatureCollection','features':features}


def geography(plan,t,resource=None,*,stations=None):
    import erfa
    points={}
    for r in station_rows(plan) if stations is None else stations:
        key=r['station_id']
        lon,lat,height=erfa.gc2gd(1,r['ecef_m'])
        points[key]={'id':key,'name':str(r.get('name') or key),'lon_deg':math.degrees(lon),'lat_deg':math.degrees(lat),
                     'height_m':float(height),'active':[],'active_count':0}
    visits=[]
    for a in plan.actions:
        if resource is not None and resource in points and resource in a.resources:
            visits.append((a.start_s,a.name,a.duration_s))
        if a.start_s<=t<a.start_s+a.duration_s:
            for station in a.resources:
                if station in points:
                    p=points[station]
                    p['active_count']+=1
                    if len(p['active'])<12:
                        p['active'].append(a.name)
    visits.sort()
    first=max(0,bisect_left(visits,(t,))-8)
    return {'stations':list(points.values()),'zones':geographic_zones(plan),'time_s':t,'epoch_utc':plan.snapshot.epoch_utc,
            'source_frame':'ITRS','display_datum':'WGS 84','transform':'ERFA gc2gd',
            'visits':[{'start_s':a,'id':b,'duration_s':c} for a,b,c in visits[first:first+16]],'visit_count':len(visits)}


def orbit_track(rows,spec,plan,start,end,cursor,limit=256):
    """Select actual positions in bounded time bins. Break paths on missing samples."""
    import numpy as np
    from planner.physics.astrometry.geometry import earth_matrices,eop_values
    epoch=plan.snapshot.epoch_utc
    cells={};segment=0;previous=None;nearest=None;nearest_row=None;count=0
    cadence=spec.get('max_gap_s')
    connected=type(cadence) in (int,float) and math.isfinite(cadence) and cadence>0
    for row in rows:
        if not isinstance(row,dict) or (spec.get('table') and row.get('table')!=spec['table']):
            continue
        t=row.get('time_s')
        xyz=[row.get(k) for k in spec['fields']]
        if type(t) not in (int,float) or not math.isfinite(t) or not _vector(xyz):
            previous=None;segment+=1;continue
        if previous is not None and (t<=previous or connected and t-previous>cadence*(1+1e-8)):
            segment+=1
        previous=t
        if not start<=t<=end:
            continue
        count+=1
        item=(float(t),xyz,segment)
        bin_id=min(limit-1,int((t-start)/(end-start)*limit))
        pair=cells.setdefault(bin_id,[item,item]);pair[1]=item
        if nearest is None or abs(t-cursor)<abs(nearest[0]-cursor):
            nearest=item
            nearest_row=row
    retained={i[0]:i for pair in cells.values() for i in pair}
    if nearest is not None:
        retained[nearest[0]]=nearest
    selected=sorted(retained.values(),key=lambda row:row[0])
    coordinates=np.asarray([r[1] for r in selected],dtype=float).reshape((-1,3))
    if spec['unit']=='km':
        coordinates*=1000.
    transform='ITRS';direction=None;links=[]
    if spec['frame'] in ('GCRS','GCRF') and selected:
        rotations=earth_matrices(epoch,[row[0] for row in selected],*eop_values(plan.snapshot.config))
        coordinates=np.einsum('nij,nj->ni',rotations,coordinates)
        transform='ERFA c2t06a (IAU 2006/2000A)'
        if spec.get('provider') in ('SOAP v0.2.0','SOAP v0.2.3'):
            from scipy.spatial.transform import Rotation
            from planner.physics.spacecraft.orientation import normalized
            orientation=plan.snapshot.config.get('orientation') or {}
            axis=orientation.get('telescope_axis_body')
            quat=[nearest_row.get('quat_'+k) for k in 'wxyz']
            if (orientation.get('frame')=='geometric_ICRF' and _vector(axis)
                    and all(type(x) in (int,float) and math.isfinite(x) for x in quat) and any(quat)):
                rotation=rotations[next(i for i,r in enumerate(selected) if r[0]==nearest[0])]
                direction=(rotation @ Rotation.from_quat(quat,scalar_first=True).apply(normalized(axis))).tolist()
            actions={a.name:a for a in plan.actions}
            for view in nearest_row.get('downlink_geometry') or []:
                if not isinstance(view,dict):
                    continue
                a=actions.get(view.get('action_id'));index=view.get('link_index')
                stations=a.parameters.get('ground_links',[]) if a else []
                if type(index) is int and 0<=index<len(stations) and _vector(stations[index].get('station_ecef_m')):
                    link=stations[index]
                    links.append({'action':a.name,'station':link.get('station_id'),'xyz':link['station_ecef_m']})
    return {'object':spec['object_id'],'source_frame':spec['frame'],'source_unit':spec['unit'],'frame':'ITRS','unit':'m',
            'epoch_utc':epoch,'time_scale':plan.snapshot.time_scale,'transform':transform,'interpolation':'none',
            'provider':spec.get('provider'),'record_count':count,'cursor_sample_s':nearest[0] if nearest else None,
            'direction_itrs':direction,'recorded_links':links,
            'segments_available':connected,'samples':[{'t':r[0],'xyz':pos.tolist(),'segment':r[2]} for r,pos in zip(selected,coordinates)]}
