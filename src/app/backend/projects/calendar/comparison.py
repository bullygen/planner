"""Read-only comparison of published actions and bounded L2 start samples."""

from collections import defaultdict

from planner.authoring import calendar_locked_actions, preview_reschedule
from planner.errors import PlannerError


def compare(service, project_id, job_id, actor, *, other_job, step=None, variant=None, other_step=None, other_variant=None):
    """Fetch both complete authorized snapshots, independent of the visible time window."""
    before, _ = service.read_job(project_id, job_id, actor, calendar=True, step=step, variant=variant)
    after, _ = service.read_job(project_id, other_job, actor, calendar=True, step=other_step, variant=other_variant)
    if (before.snapshot.epoch_utc, before.snapshot.time_scale) != (after.snapshot.epoch_utc, after.snapshot.time_scale):
        raise PlannerError('CALENDAR_EPOCH_MISMATCH', 'Для сравнения выберите планы с одинаковой эпохой и шкалой времени.')

    def group(plan):
        rows = defaultdict(list)
        for action in plan.actions:
            rows[(action.goal_id, action.kind, action.target_id)].append(action)
        return rows

    def timing(action):
        return {'id':action.name, 'start_s':action.start_s, 'duration_s':action.duration_s} if action else None

    def requests(plan):
        assigned = {action.goal_id for action in plan.actions}
        stamp = plan.snapshot.provenance.get('system_program')
        if not stamp:
            return assigned.intersection(plan.goals.items)
        return {name for category in ('observation_goals','transfer_goals')
                for name, goals in stamp.get(category, {}).items() if assigned.intersection(goals)}

    first, second = group(before), group(after)
    result = dict(unchanged=0, moved=0, resized=0, lost=0, added=0, rows=[],
                  lost_requests=sorted(requests(before)-requests(after)))
    for key in dict.fromkeys([*first, *second]):
        left, right = first[key], second[key]
        # Preserve stable action IDs for repeats. A new compilation may assign
        # different action names, so pair the remainder in chronological order.
        right_by_id = {a.name:a for a in right}
        pairs = [(a, right_by_id.pop(a.name, None)) for a in left]
        extra = sorted(right_by_id.values(), key=lambda a:a.start_s, reverse=True)
        for a,b in sorted(pairs, key=lambda pair:pair[0].start_s):
            if b is None and extra:
                b = extra.pop()
            if b is None:
                result['lost'] += 1
            elif (a.start_s,a.duration_s)==(b.start_s,b.duration_s):
                result['unchanged'] += 1
                continue
            else:
                result['moved'] += int(a.start_s!=b.start_s)
                result['resized'] += int(a.duration_s!=b.duration_s)
            result['rows'].append(dict(goal=key[0], kind=key[1], target=key[2], before=timing(a), after=timing(b)))
        for b in reversed(extra):
            result['added'] += 1
            result['rows'].append(dict(goal=key[0], kind=key[1], target=key[2], before=None, after=timing(b)))
    return result


def _neighbours(plan, focus, conflicts, at):
    """Include explicit precedence and ON/OFF pairs even on different instruments."""
    linked = set()
    config = plan.snapshot.config
    if focus:
        science = config.get('science')
        radiometer = science.get('radiometer') if isinstance(science, dict) else None
        pairs = radiometer.get('on_off_pairs') if isinstance(radiometer, dict) else None
        for rule in [*(config.get('constraints') or []), *(pairs or [])]:
            if hasattr(rule, 'to_dict'):
                rule = rule.to_dict()
            if isinstance(rule, dict):
                expr = rule.get('expression', rule)
                if isinstance(expr, dict):
                    goals = {expr[k] for k in ('before','after','on_goal','off_goal') if isinstance(expr.get(k),str)}
                    if focus.goal_id in goals:
                        linked.update(goals)
    def priority(a):
        if a.name in conflicts:
            return 0
        if not focus:
            return 3
        if a.goal_id in linked:
            return 1
        if set(a.resources).intersection(focus.resources) or a.target_id and a.target_id == focus.target_id:
            return 2
        return 3
    return sorted((a for a in plan.actions if a is not focus and priority(a)<3),
                  key=lambda a:(priority(a),abs(at-a.start_s),a.name))


def _point(trial, name):
    """A score is a preference, never a waiver of a hard conflict."""
    conflicts = trial['conflicts']
    complete = trial['conflict_count']==len(conflicts)
    blocked = any(not c['actions'] or name in c['actions'] for c in conflicts)
    return dict(start_s=trial['start_s'], suitability=trial['suitability'],
                available=False if blocked else True if complete else None)


def forecast_starts(plan, program, blocks, action_id, changes, report):
    """Sample direct displacements with the same L2 checker, without dispatching a repair job."""
    actions = {a.name:a for a in plan.actions}
    edits = {row['action_id']:row for row in changes}
    focus = actions.get(action_id)
    patch = edits.get(action_id, {}).get('patch', {})
    center = patch.get('start_s', focus.start_s if focus else 0.)
    locked = calendar_locked_actions(plan) | set(edits)
    starts = report['starts']
    # Preserve the selected start even if all other samples exhaust the budget.
    trials = sorted(starts, key=lambda row:abs(row['start_s']-center))
    def contacts(trial):
        return {key for c in trial['conflicts'] if action_id in c['actions']
                for key in c['actions'] if key!=action_id}
    related = set().union(*(contacts(trial) for trial in starts))
    neighbours = _neighbours(plan, focus, related, center)
    direct = contacts(trials[0])
    neighbours.sort(key=lambda a:(a.name not in direct, a.name in locked))
    report['related_count'] = len(neighbours)
    report['group'] = [dict(id=action_id,start_s=center,locked=False,points=[_point(t,action_id) for t in starts])]
    # Each call checks up to 17 centres on the full draft. Bound the total cost
    # as plan size increases and distinguish untested actions from lost ones.
    budget = min(24, 2400 // max(1,len(plan.actions)))
    def alternatives(name, draft):
        nonlocal budget
        if not budget or name not in actions:
            return None
        budget -= 1
        try:
            result = preview_reschedule(plan, program=program, blocks=blocks, action_id=name,
                                         changes=[*draft.values(),dict(action_id=name,patch={'start_s':actions[name].start_s})])
        except PlannerError:
            return None
        return [_point(t,name) for t in result['starts']]

    for trial in trials:
        draft = edits.copy()
        draft[action_id] = {**draft.get(action_id, {}), 'action_id':action_id,
                            'patch':{**patch,'start_s':trial['start_s']}}
        blocked = any(set(c['actions']) == {action_id} for c in trial['conflicts'])
        impact = trial['forecast'] = dict(moves=[], risk=[], fixed=[], unknown=[], blocked=blocked,
                                          partial=trial['conflict_count']>len(trial['conflicts']))
        sampled = {}
        if trial is trials[0]:
            for neighbour in neighbours[:4]:
                key = neighbour.name
                t = edits.get(key, {}).get('patch', {}).get('start_s', neighbour.start_s)
                points = None if key in locked else alternatives(key, draft)
                report['group'].append(dict(id=key, start_s=t, locked=key in locked, points=points or []))
                sampled[key] = points
        # A previous proposal may occupy another neighbour's former alternative.
        # Test each additional move against the already proposed moves.
        if blocked:
            continue
        for key in sorted(contacts(trial)):
            if key in locked:
                impact['fixed'].append(key)
                continue
            points = sampled[key] if key in sampled and not impact['moves'] else alternatives(key, draft)
            if not points or any(p['available'] is None for p in points):
                impact['unknown'].append(key)
                continue
            free = [p for p in points if p['available']]
            if not free:
                impact['risk'].append(key)
                continue
            initial = actions[key].start_s
            best = min(free, key=lambda point:abs(initial-point['start_s']))
            if best['start_s']!=initial:
                impact['moves'].append({'id':key, 'start_s':best['start_s']})
                draft[key] = {'action_id':key,'patch':{'start_s':best['start_s']}}
    return report
