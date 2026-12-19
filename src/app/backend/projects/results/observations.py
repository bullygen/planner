"""One projection of immutable observation requests for Gantt, Goals and script inputs."""

from collections import defaultdict

from planner.domain import DataProduct
from planner.domain.content import digest
from planner.runtime.telemetry.schedule_activities import action_key


def pinned_world(service, connection, project_id, revision, plan):
    stamp = plan.scenario.provenance.get('system_program', {})
    name = stamp.get('system_name')
    if name:
        version = service._revision(connection, project_id, revision)
        item = service._snapshot(project_id, version).get_item(name)
        if isinstance(item, DataProduct) and digest(item.data) == stamp.get('system_hash'):
            return item.data


def request_goals(plan):
    stamp = plan.scenario.provenance.get('system_program', {})
    if 'observation_goals' in stamp:
        return stamp['observation_goals']
    return {key: [key] for key, goal in plan.goals.items.items()
            if goal.parameters.get('produces_observations') or goal.kind in
            ('science_scan', 'calibration_scan', 'point', 'system_observation', 'observe', 'observation')}


def sessions(plan, mapping):
    """Number logical observations across the full plan, once per action regardless of actor count."""
    requests = {goal: rid for rid, keys in mapping.items() for goal in keys}
    ordered = sorted((a for a in plan.actions if a.goal_id in requests), key=lambda a: (a.start_s, a.name))
    for number, action in enumerate(ordered, 1):
        yield number, requests[action.goal_id], action


def _sources(world, plan):
    stamp = plan.scenario.provenance.get('system_program', {})
    sources = {c['id']: dict(id=c['id'], title=c['title'], component=c, models=[])
               for c in world.get('components', []) if 'target' in c['roles']}
    bindings = {(b['input_ref'], b['object_id'][7:]): b['component_id']
                for b in world.get('model_bindings', []) if b['object_id'].startswith('source:')}
    candidates = defaultdict(set)
    for (_, key), sid in bindings.items():
        candidates[key].add(sid)
    config = plan.scenario.config
    inputs = [(stamp.get('input_ref'), config)]
    inputs.extend((ref, record['intent']['scenario']['config'])
                  for ref, record in config.get('system_programs', {}).items() if 'intent' in record)
    for ref, cfg in inputs:
        for model in cfg.get('sources') or ():
            if not isinstance(model, dict) or not isinstance(model.get('source_id'), str):
                continue
            key = model['source_id']
            sid = bindings.get((ref, key), key)
            if ref is None and len(candidates[key]) == 1:
                sid = next(iter(candidates[key]))
            sources.setdefault(sid, dict(id=sid, title=model.get('name') or sid, models=[]))['models'].append(
                {**model, 'input_ref': ref})
    return sources


def catalogue(plan, world, executed):
    """No unique run means unknown execution. Completion here describes L3 time, never L4 quality."""
    world = world or {}
    mapping = request_goals(plan)
    declared = {r['id']:r for r in world.get('observations', [])}
    sources = _sources(world, plan)
    confirmed = None if executed is None else {action_key(a) for a in executed}
    rows, visits = [], []
    by_request = defaultdict(list)
    by_source = defaultdict(list)
    for number, rid, a in sessions(plan, mapping):
        target = declared.get(rid, {}).get('target_id', a.target_id)
        row = dict(number=number, request_id=rid, goal_id=a.goal_id, source_id=target,
                   action_id=a.name, start_s=a.start_s, duration_s=a.duration_s, resources=a.resources,
                   executed=None if confirmed is None else action_key(a) in confirmed)
        visits.append(row)
        by_request[rid].append(row)
    for rid, keys in mapping.items():
        goals = [plan.goals.items[k] for k in keys if k in plan.goals.items]
        request = declared.get(rid, {})
        sid = request.get('target_id') or (goals[0].target_id if goals else None)
        if sid:
            sources.setdefault(sid, dict(id=sid, title=sid, models=[]))
        times = defaultdict(float)
        for visit in by_request[rid]:
            if visit['executed']:
                times[visit['goal_id']] += visit['duration_s']
        complete = bool(goals) and len(goals) == len(keys) and all(times[g.name]+1e-9 >= g.duration_s for g in goals)
        status = ('unscheduled' if not by_request[rid] else 'unknown' if confirmed is None else
                  'complete' if complete else 'partial' if sum(times.values()) else 'not_executed')
        row = dict(id=rid, source_id=sid, status=status, request=request,
                   goals=[g.to_dict() for g in goals], required_s=sum(g.duration_s for g in goals),
                   scheduled_s=sum(v['duration_s'] for v in by_request[rid]),
                   executed_s=None if confirmed is None else sum(times.values()),
                   sessions=[v['number'] for v in by_request[rid]])
        rows.append(row)
        by_source[sid].append(row)
    for sid, source in sources.items():
        requests = by_source[sid]
        source.update(requests=len(requests), scheduled=sum(bool(r['sessions']) for r in requests),
                      completed=None if confirmed is None else sum(r['status']=='complete' for r in requests),
                      executed_s=None if confirmed is None else sum(r['executed_s'] for r in requests))
    summary = dict(requests=len(rows), scheduled_requests=sum(bool(r['sessions']) for r in rows),
                   completed_requests=None if confirmed is None else sum(r['status']=='complete' for r in rows),
                   sources=len(sources), requested_sources=sum(bool(s['requests']) for s in sources.values()),
                   observed_sources=None if confirmed is None else sum(s['executed_s']>0 for s in sources.values()),
                   sessions=len(visits), executed_sessions=None if confirmed is None else sum(v['executed'] for v in visits))
    return dict(requests=rows, sources=list(sources.values()), sessions=visits, summary=summary)


def report(store, project_id, plan, source, world, streams):
    from aps_app.projects.calendar.series import saved_rows
    twins = [owner for _, _, _, owner, field in streams if field == 'telemetry']
    executed = saved_rows(store, project_id, twins[0], 'executed_actions') if len(twins) == 1 else None
    return dict(source=source, executions=len(twins), epoch_utc=plan.scenario.epoch_utc,
                **catalogue(plan, world, executed))
