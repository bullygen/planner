"""Project one saved schedule onto its carriers and mounted instruments, without dispatching models."""
import math


def action_key(action):
    def value(name):
        return action.get(name) if isinstance(action, dict) else getattr(action, name, None)
    return tuple(value(k) for k in ('name', 'goal_id', 'kind', 'target_id', 'start_s', 'duration_s'))


class ActivityProjection:
    """Read the world that produced this plan; keep logical action IDs for edits and replay."""

    def __init__(self, plan, world=None, executed=()):
        scene = plan.scenario
        self.domain = getattr(scene, 'scenario', '')
        cfg = scene.config
        self.geometric_ground = self.domain=='svlbi' and not cfg.get('ground_drive')
        self.executed = {action_key(row) for row in executed}
        self.labels, self.kinds, self.native = {}, {}, {}
        self.mounts, self.feeds, self.requests = {}, {}, {}
        sources = cfg.get('sources')
        self.targets = {s['source_id']:s.get('name') or s['source_id'] for s in (sources if isinstance(sources,list) else [])
                        if isinstance(s,dict) and isinstance(s.get('source_id'),str)}
        self.stations = {}
        # Native contracts also cover older snapshots without a world.
        if self.domain in ('spacecraft','svlbi'):
            self.actor('spacecraft','Платформа КА','spacecraft')
        stations = cfg.get('stations')
        for station in stations if isinstance(stations,list) else []:
            if isinstance(station,dict) and isinstance(station.get('station_id'),str):
                sid = station['station_id']
                key = 'station:'+sid if self.domain=='svlbi' else sid
                self.stations[sid] = key
                self.actor(key,station.get('name') or sid,'antenna')
        instruments = cfg.get('system_instruments')
        for fid, feed in (instruments.items() if isinstance(instruments,dict) else ()):
            if not isinstance(feed,dict):
                continue
            self.actor(fid,feed.get('title') or fid,'instrument')
            owner = self.stations.get(feed.get('carrier_id'))
            if owner is not None or self.domain in ('spacecraft','svlbi'):
                self.mounts[fid] = owner or 'spacecraft'
        array = cfg.get('svlbi_receivers')
        for fid, feed in (array.items() if isinstance(array,dict) else ()):
            if isinstance(feed,dict) and isinstance(feed.get('carrier'),str):
                owner = feed['carrier']
                self.actor(fid,'Приёмник '+str(feed.get('band',''))+' · '+self.labels.get(owner,owner),'instrument')
                self.mounts[fid] = owner
                self.feeds[fid] = feed
        science = cfg.get('science')
        radiometer = science.get('radiometer') if isinstance(science,dict) else None
        pairs = radiometer.get('on_off_pairs',[]) if isinstance(radiometer,dict) else []
        self.on = {p.get('on_goal') for p in pairs if isinstance(p,dict)}
        self.off = {p.get('off_goal') for p in pairs if isinstance(p,dict)}

        if world:
            stamp = scene.provenance.get('system_program',{})
            for component in world['components']:
                key, roles = component['id'], component['roles']
                if 'target' in roles:
                    self.targets[key] = component['title']
                kind = ('spacecraft' if component['kind']=='spacecraft' else 'antenna' if component['kind'] in
                        ('antenna','ground_antenna','ground_station') else 'instrument' if 'instrument' in roles else component['kind'])
                self.actor(key,component['title'],kind)
            for binding in world.get('model_bindings',[]):
                if stamp.get('input_ref') and binding['input_ref'] != stamp['input_ref']:
                    continue
                key, obj = binding['component_id'], binding['object_id']
                self.native[obj] = key
                if obj.startswith('station:'):
                    self.stations[obj[8:]] = key
                    self.native[obj if self.domain=='svlbi' else obj[8:]] = key
                    self.kinds[key] = 'antenna'
                elif obj=='spacecraft':
                    self.kinds[key] = 'spacecraft'
                elif obj.startswith('instrument:'):
                    self.native[obj[11:]] = key
                elif obj.startswith('source:') and key in self.targets:
                    self.targets[obj[7:]] = self.targets[key]
            self.mounts.update({m['instrument_id']:m['carrier_id'] for m in world.get('mounts',[])})
            by_id = {r['id']:r for r in world.get('observations',[])}
            for request_id, request in by_id.items():
                for gid in stamp.get('observation_goals',{}).get(request_id, [request_id]):
                    self.requests[gid] = request

    def actor(self, key, name, kind):
        self.labels[key] = name
        self.kinds[key] = kind

    def project(self, action):
        p = getattr(action,'parameters',{}) or {}
        kind = action.kind
        request = self.requests.get(action.goal_id)
        command = (p.get('soap') or {}).get('kind') if isinstance(p.get('soap'),dict) else None
        spacecraft_mode = 'scan_motion' if command=='scan' else 'hold'
        relevant = list(dict.fromkeys(self.native.get(r,r) for r in action.resources))
        confirmed = action_key(action) in self.executed
        result = {}
        def add(actor, mode, basis='plan'):
            if actor is not None:
                result[actor] = {'actor':actor, 'mode':mode, 'role':self.kinds.get(actor,'resource'), 'basis':basis}
        observing = request is not None or p.get('produces_observations') is True or kind in ('science_scan','calibration_scan','point','system_observation')
        if observing:
            mode = ('reference' if action.goal_id in self.off else 'on_source' if action.goal_id in self.on else
                    'calibrate' if kind=='calibration_scan' else 'expose')
            participants = request['instrument_ids'] if request else p.get('instrument_ids', [])
            if not participants:
                participants = [r for r in relevant if self.kinds.get(r)=='instrument']
            if not participants and self.feeds:
                selected = {'spacecraft', *('station:'+sid for sid in p.get('ground_station_ids',[]))}
                participants = [self.native.get('instrument:'+fid,fid) for fid,f in self.feeds.items()
                                if f['carrier'] in selected and f['band'] in p.get('bands',[])]
            for feed in participants:
                actor = self.native.get('instrument:'+feed,feed) if not request else feed
                owner = self.mounts.get(actor)
                ground_geometry = self.geometric_ground and self.kinds.get(owner)=='antenna'
                basis = 'executed_action' if confirmed and not ground_geometry else 'plan'
                carrier_mode = {'antenna':'track','spacecraft':spacecraft_mode}.get(self.kinds.get(owner),'support')
                add(owner,carrier_mode,'geometric_track' if ground_geometry else basis)
                add(actor,mode,basis)
        for actor in relevant:
            if actor in result:
                continue
            role = self.kinds.get(actor)
            if observing and role in ('antenna','spacecraft'):
                mode = 'track' if role=='antenna' else spacecraft_mode
            elif role=='spacecraft' and command and kind!='stabilize_after_dump':
                mode = {'slew':'slew','dump':'dump','scan':'scan_motion','stop':'hold' if p.get('requires_pointing') else 'stop'}.get(command,command)
            else:
                mode = {'momentum_dump':'dump','stabilize_after_dump':'stabilize','slew':'slew'}.get(kind,kind)
            add(actor,mode,'executed_action' if confirmed and not (self.geometric_ground and role=='antenna') else 'plan')
        if not result:
            add('Без ресурса',kind)
        # A provider can publish operation names for the actors of this action.
        # Display metadata cannot introduce a participant or certify an execution.
        declared = (getattr(action,'provenance',None) or {}).get('calendar_modes')
        if isinstance(declared,dict):
            for actor, mode in declared.items():
                key = actor if actor in result else self.native.get(actor)
                if key in result and isinstance(mode,str) and mode.strip():
                    if mode=='lock':
                        mode = {'spacecraft':'hold','antenna':'track'}.get(self.kinds.get(key),'lock')
                    result[key]['mode'] = mode
                    result[key]['basis'] = 'declared_mode'
        return list(result.values())


def drive_intervals(trace, start, end, activities, actions, page_ids, offset, limit):
    """The saved drive trace identifies acquisition and settling before the scan clock."""
    result, extra = [], set()
    for row in trace:
        if not isinstance(row,dict):
            continue
        motion = row.get('movement')
        key, sid = row.get('action_id'),row.get('station_id')
        if not isinstance(motion,dict) or key not in actions or sid not in activities.stations:
            continue
        t, acquire, settle = row.get('slew_start_s'),motion.get('acquisition_s'),motion.get('settle_s')
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (t,acquire,settle)) or min(acquire,settle)<0:
            continue
        action = actions[key]
        if key not in page_ids:
            if offset or (action.start_s<end and action.start_s+action.duration_s>start):
                continue
            if key not in extra and len(extra)>=limit:
                continue
        phases = [('slew',t,acquire),('settle',t+acquire,settle)]
        ready = t+acquire+settle
        if row.get('drive_model')=='continuous-tracking-v3' and row.get('time_s')==action.start_s and ready<action.start_s:
            phases.append(('track',ready,action.start_s-ready))
        for mode, begin, duration in phases:
            if duration>0 and begin<end and begin+duration>start:
                result.append({'action_id':key,'actor':activities.stations[sid],'mode':mode,'basis':'drive_trace',
                               'target':action.target_id,'start_s':begin,'duration_s':duration,'scan_start_s':action.start_s})
                if key not in page_ids:
                    extra.add(key)
    return result
