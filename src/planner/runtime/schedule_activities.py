"""Project one saved schedule onto its carriers and mounted instruments, without dispatching models."""
import math
from collections import Counter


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
        self.transfers = cfg.get('system_transfers', {})
        self.executed = {action_key(row) for row in executed}
        self.labels, self.kinds, self.native = {}, {}, {}
        self.transmitters = {}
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
        for key, item in (cfg.get('system_transmitters') or {}).items():
            channel = item['channel_id']
            self.transmitters[channel] = key
            self.actor(key, item['title'], 'transmitter')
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
            titles = Counter(component['title'] for component in world['components'])
            for component in world['components']:
                key, roles = component['id'], component['roles']
                if 'target' in roles:
                    self.targets[key] = component['title']
                kind = ('spacecraft' if component['kind']=='spacecraft' else 'antenna' if component['kind'] in
                        ('antenna','ground_antenna','ground_station') else 'instrument' if 'instrument' in roles else component['kind'])
                title = component['title']
                self.actor(key, title if titles[title] == 1 else f'{title} · {key}', kind)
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
                elif obj.startswith('transmitter:'):
                    self.native[obj] = key
                    self.kinds[key] = 'transmitter'
                elif obj.startswith('source:') and key in self.targets:
                    self.targets[obj[7:]] = self.targets[key]
            self.mounts.update({m['instrument_id']:m['carrier_id'] for m in world.get('mounts',[])})
            by_id = {r['id']:r for r in world.get('observations',[])}
            for request_id, request in by_id.items():
                for gid in stamp.get('observation_goals',{}).get(request_id, [request_id]):
                    self.requests[gid] = request
        for channel, key in self.transmitters.items():
            self.native['brtk_'+channel] = self.native.get('transmitter:'+key, key)

    def transmitter(self, channel):
        return self.native.get('brtk_'+channel, 'brtk_'+channel)

    def actor(self, key, name, kind):
        self.labels[key] = name
        self.kinds[key] = kind

    def plan_resource_id(self, resource):
        """Resolve a resource in the namespace in which this plan was scheduled."""
        if self.domain == 'composed-system':
            return resource
        return self.native.get(resource, resource)

    def project(self, action):
        p = getattr(action,'parameters',{}) or {}
        kind = action.kind
        request = self.requests.get(action.goal_id)
        command = (p.get('soap') or {}).get('kind') if isinstance(p.get('soap'),dict) else None
        spacecraft_mode = 'scan_motion' if command=='scan' else 'hold'
        # In a common program the resource is already a world-wide component ID.
        # Identical local IDs on two spacecraft must stay distinct.
        relevant = list(dict.fromkeys(self.plan_resource_id(r) for r in action.resources))
        confirmed = action_key(action) in self.executed
        result = {}
        def add(actor, mode, basis='plan'):
            if actor is not None:
                result[actor] = {'actor':actor, 'mode':mode, 'role':self.kinds.get(actor,'resource'), 'basis':basis}
        observing = request is not None or p.get('produces_observations') is True or kind in ('science_scan','calibration_scan','point','system_observation')
        transfer = self.transfers.get(action.goal_id) if kind == 'system_transfer' else None
        if transfer:
            basis = 'executed_action' if confirmed else 'plan'
            add(transfer['transmitter_component_id'], 'transmit', basis)
            add(transfer['receiver_component_id'], 'receive', basis)
        if self.domain in ('spacecraft','svlbi') and kind.startswith('downlink'):
            channels = p.get('channel_ids')
            if channels is None:
                channels = [kind[-1]] if kind in ('downlink_a','downlink_b') else []
            for channel in channels:
                if channel in ('a','b'):
                    add(self.transmitter(channel), 'transmit', 'executed_action' if confirmed else 'plan')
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
        simultaneous = []
        if isinstance(declared,dict):
            for actor, mode in declared.items():
                key = actor if actor in result else self.native.get(actor)
                if key in result and isinstance(mode,str) and mode.strip():
                    if mode=='lock':
                        role = self.kinds.get(key)
                        if result[key]['mode'] == 'transmit':
                            role = 'transmitter'
                        mode = {'spacecraft':'hold','antenna':'track','transmitter':'mount_track'}.get(role,'lock')
                    if result[key]['mode'] in ('transmit','receive') and mode != result[key]['mode']:
                        simultaneous.append({**result[key], 'mode':mode, 'basis':'declared_mode'})
                        continue
                    result[key]['mode'] = mode
                    result[key]['basis'] = 'declared_mode'
        return [*result.values(), *simultaneous]


def visible_activities(parts, start, duration, movements):
    """A recorded drive replaces a declared duplicate while its radio contact stays visible."""
    contacts = {part['actor'] for part in parts if part['mode'] in ('transmit', 'receive')}
    return [part for part in parts if part['basis'] != 'declared_mode' or part['actor'] not in contacts
            or not any(move['actor'] == part['actor'] and move['mode'] == part['mode']
                       and move['start_s'] <= start and start + duration <= move['start_s'] + move['duration_s']
                       for move in movements)]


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


def participant_intervals(plan, world, streams, start, end, page_ids, offset, limit, *, projection=None):
    """Place saved motion of native ground and spacecraft antennas on the common clock."""
    from types import SimpleNamespace
    actions = {a.goal_id: a for a in plan.actions}
    programs = plan.scenario.config.get('system_programs', {})
    links = plan.scenario.config.get('system_transfers', {})
    result = []
    for model, rows in streams:
        record = programs.get(model)
        if model is None and projection is not None:
            common = {a.name:a for a in plan.actions if a.kind.startswith('downlink')}
        elif record:
            common = {native: actions[key] for field in ('observation_goals', 'transfer_goals')
                      for key, names in record.get(field, {}).items() if key in actions for native in names}
        else:
            continue
        stations = {b['object_id'][8:]: b['component_id'] for b in (world or {}).get('model_bindings', [])
                    if b['input_ref'] == model and b['object_id'].startswith('station:')}
        pending = {}

        def add(span):
            if span and span['duration_s'] > 0 and start < span['start_s'] + span['duration_s'] and span['start_s'] < end:
                result.append(span)

        def ground_rows():
            for row in rows:
                for sample in row.get('transmitter_axes', []):
                    action = common.get(sample['action_id'])
                    if not action or offset and action.name not in page_ids:
                        continue
                    if model is None:
                        actor = projection.transmitter(sample['channel_id'])
                        target = sample['station_id']
                    else:
                        link = links.get(action.goal_id, {})
                        if link.get('sender') != model:
                            continue
                        actor = link['transmitter_component_id']
                        target = link['receiver_component_id']
                    now = sample['time_s']
                    prior = pending.pop(actor, None)
                    if prior and prior['action_id'] == action.name:
                        prior['duration_s'] = now - prior['start_s']
                    # The old and current L3 traces label in-contact axis samples "transmit".
                    # The pointing controller still follows the station throughout that interval.
                    mode = {'acquire':'mount_acquire', 'track':'mount_track', 'transmit':'mount_track'}.get(sample['mode'])
                    if prior and (not mode or prior['mode'] != mode or prior['action_id'] != action.name):
                        add(prior)
                        prior = None
                    if mode:
                        pending[actor] = prior or {'action_id':action.name, 'actor':actor, 'mode':mode,
                            'basis':'mount_trace', 'target':target, 'start_s':now,
                            'duration_s':0., 'scan_start_s':action.start_s}
                if isinstance(row.get('movement'), dict) and row.get('action_id') in common:
                    yield {**row, 'action_id':common[row['action_id']].name}

        moves = drive_intervals(ground_rows(), start, end, SimpleNamespace(stations=stations),
                               {a.name:a for a in common.values()}, page_ids, offset, limit)
        result.extend({**move, 'basis':'native_drive_trace'} for move in moves)
        for span in pending.values():
            add(span)
    return result
