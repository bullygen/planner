"""Resource/time projections and versioned overlays of immutable MSB job results."""

import math

from planner.domain import PlanEvaluation, ScheduleCandidate
from planner.errors import PlannerError


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def window(plan, source, *, start_s=None, end_s=None, offset=0, limit=100, world=None, executed=(), trace=None, participants=()):
    from planner.runtime.schedule_activities import ActivityProjection, drive_intervals, participant_intervals, visible_activities
    from aps_app.projects.calendar_axes import axis_ticks, clock_ticks, utc_labels
    from aps_app.projects.calendar_solver import domain_bands, origins
    horizon = plan.scenario.horizon_s
    start = 0. if start_s is None else start_s
    end = horizon if end_s is None else end_s
    if not finite(start) or not finite(end) or start >= end or not 1 <= limit <= 100 or offset < 0:
        raise PlannerError('PAGE_INVALID', 'Нужен конечный интервал и страница до 100 действий')
    roles = ActivityProjection(plan, world, executed)
    rows = []
    matched = 0
    bin_count = 96
    changes = [0] * (bin_count + 1)
    width = (end - start) / bin_count
    for action in plan.actions:
        if action.start_s >= end or action.start_s + action.duration_s <= start:
            continue
        matched += 1
        first = min(bin_count-1, int((max(start, action.start_s)-start)/width))
        last = min(bin_count, max(first+1, math.ceil((min(end, action.start_s+action.duration_s)-start)/width)))
        changes[first] += 1
        changes[last] -= 1
        if matched <= offset or len(rows) == limit:
            continue
        goal = plan.goals.items.get(action.goal_id)
        rows.append(dict(id=action.name, goal=action.goal_id, target=action.target_id, kind=action.kind,
                         start_s=action.start_s, duration_s=action.duration_s, resources=action.resources,
                         activities=roles.project(action), target_label=roles.targets.get(action.target_id,action.target_id),
                         locked=action.locked or action.start_s < plan.scenario.config.get('past_until_s', 0),
                         windows=[[w.start_s, w.end_s] for w in goal.windows if w.start_s < end and w.end_s > start] if goal else []))
    density = []
    if matched > limit:
        active = 0
        for i, delta in enumerate(changes[:-1]):
            active += delta
            if active:
                density.append({'start_s':start + i*width, 'end_s':min(end,start+(i+1)*width), 'actions':active})
    keys = {a['id'] for a in rows}
    boundary = [{'action_id': item['action_id'], 'station_id': item.get('station_id'), 'time_s': item.get('time_s'),
                 'entry_state': item['entry_state']} for item in plan.state_trace
                if isinstance(item, dict) and item.get('action_id') in keys and 'entry_state' in item]
    diagnostics = {k: plan.diagnostics[k] for k in ('check_level','search_window_s','planning_quantum_s','gds_grid_cells',
                   'gds_counters','stop_reason','iterations','solver_calls') if k in plan.diagnostics}
    engine = plan.diagnostics.get('engine')
    if hasattr(engine, 'to_dict'):
        engine = engine.to_dict()
    if isinstance(engine, dict):
        diagnostics['solver_methods'] = engine.get('capabilities',{}).get('solver_methods',[])
        diagnostics['engine'] = {k:engine[k] for k in ('name','plugin_id','plugin_version','implementation_digest') if k in engine}
    clock = clock_ticks(plan.scenario.epoch_utc,start,end)
    instants = utc_labels(plan.scenario.epoch_utc, clock + [row['start_s'] for row in rows])
    for row, instant in zip(rows, instants[len(clock):], strict=True):
        row['start_utc'] = instant
    movements = drive_intervals(plan.state_trace if trace is None else trace, start, end, roles,
                                {a.name:a for a in plan.actions}, keys, offset, limit) if roles.stations else []
    if participants:
        movements.extend(participant_intervals(plan, world, participants, start, end, keys, offset, limit, projection=roles))
    by_action = {}
    for move in movements:
        by_action.setdefault(move['action_id'], []).append(move)
    for row in rows:
        row['activities'] = visible_activities(row['activities'], row['start_s'], row['duration_s'], by_action.get(row['id'], ()))
    search = plan.diagnostics.get('gds_search_view')
    bands = domain_bands(search,start,end)
    if isinstance(search, dict) and search.get('schema')=='gds-search-view-1':
        quantum = search.get('quantum_s')
        if finite(quantum) and quantum>0:
            diagnostics['planning_quantum_s'] = quantum
    last_violations = plan.diagnostics.get('last_candidate_violations')
    if isinstance(last_violations, list):
        failures = [v for v in last_violations if isinstance(v,dict) and isinstance(v.get('code'),str)
                    and isinstance(v.get('message'),str) and isinstance(v.get('activity_ids',[]),list)]
        if failures:
            diagnostics['last_candidate_violations'] = failures[:100]
            diagnostics['last_candidate_violation_count'] = len(failures)
            if type(plan.diagnostics.get('physical_checks')) is int:
                diagnostics['physical_checks'] = plan.diagnostics['physical_checks']
    for band in bands:
        band['resources'] = [roles.plan_resource_id(r) for r in band['resources']]
    displayed = {part['actor'] for row in rows for part in row['activities']}
    displayed.update(move['actor'] for move in movements)
    displayed.update(resource for band in bands for resource in band['resources'])
    return {'resource_labels':{key:roles.labels.get(key,key) for key in displayed},
            'drive_intervals':movements, 'solver_origin':origins(plan),'domain_bands':bands,
            'source': source, 'matched':matched, 'density':density, 'diagnostics': diagnostics, 'entry_states': boundary[:100], 'entry_state_count': len(boundary), 'epoch_utc': plan.scenario.epoch_utc, 'time_scale': plan.scenario.time_scale,
            'time_axis':axis_ticks(start,end,count=6,locations=clock if len(clock)>1 else None),
            'clock_ticks_s':clock, 'clock_ticks_utc':instants[:len(clock)], 'horizon_s': horizon, 'scheduler_id': plan.scenario.profile.scheduler, 'program_source': (plan.scenario.provenance.get('system_program') or {}).get('system_name'),
            'status': plan.status, 'recalculate': plan.provenance.get('calendar_overlay', {}).get('recalculate', []),
            'checked_hash': plan.checked_hash, 'actions': rows,
            'next_offset': offset + limit if matched > offset + limit else None,
            'violations': [v.to_dict() for v in plan.violations[:100]], 'violation_count': len(plan.violations),
            'repair_receipt': plan.diagnostics.get('repair_receipt')}


def outputs(project, publications, output, operation):
    from planner.domain import OptimizationResult
    from planner.domain.run_outputs import optimization_plans, recorded_output
    from planner.runtime.pipelines import FORMAT
    if getattr(output, 'format_id', None) == FORMAT:
        steps = [key for key, row in output.data.get('steps', {}).items() if row.get('status') == 'COMPLETE'
                 and isinstance(row.get('output'), dict) and isinstance(row['output'].get('value', row['output']), dict)
                 and row['output'].get('value', row['output']).get('type') in ('ScheduleCandidate', 'PlanEvaluation', 'OptimizationResult')]
    else:
        steps = [None] if isinstance(output, (ScheduleCandidate, PlanEvaluation, OptimizationResult)) else []
    for step in steps:
        _, value = recorded_output(project, publications, output, operation=operation, step=step)
        typ = value.get('type') if isinstance(value, dict) else type(value).__name__
        if typ == 'OptimizationResult':
            for variant, point in optimization_plans(value):
                yield {'step': step, 'variant': variant, 'name': point['schedule'],
                       'objectives': point.get('objectives', {}), 'units': point.get('objective_units', {}),
                       'available': point['schedule'] in publications}
        else:
            yield {'step': step, 'name': value['name'] if isinstance(value, dict) else value.name}

def revised_program(service, project_id, branch_id, actor, plan, source, name, changes):
    from planner.domain import DataProduct
    from planner.domain.program_origin import validate_program_origin
    from planner.domain.run_outputs import validate_calendar_changes
    from planner.plugins.experiment.composition import revise_program_times
    from planner.storage.local_project_store import digest
    validate_calendar_changes(name, changes)
    validate_program_origin(plan)
    stamp = plan.scenario.provenance['system_program']
    snapshot = service.read(project_id, branch_id, actor, revision=source['revision'])['project']
    raw = snapshot.get('items', {}).get(stamp['system_name'])
    if not raw or raw.get('type') != 'DataProduct' or digest(raw.get('data')) != stamp['system_hash']:
        raise PlannerError('CALENDAR_PROGRAM_SOURCE_MISSING', 'В исходной ревизии нет закреплённой программы этого варианта')
    actions = {a.name: a for a in plan.actions}
    requests = {}
    for key in ('observation_goals', 'transfer_goals'):
        for request, goals in stamp.get(key, {}).items():
            for goal in goals:
                requests.setdefault(goal, []).append(request)
    timings = {}
    for change in changes:
        action = actions.get(change['action_id'])
        matches = requests.get(action.goal_id, []) if action else []
        if len(matches) != 1:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Действию должно соответствовать одно исходное задание')
        if action.locked or action.start_s < plan.scenario.config.get('past_until_s', 0):
            raise PlannerError('LOCKED_PLAN', 'Зафиксированное действие или прошлое менять нельзя')
        patch = change['patch']
        timing = (patch.get('start_s', action.start_s), patch.get('duration_s', action.duration_s))
        if timing[0] < plan.scenario.config.get('past_until_s', 0):
            raise PlannerError('LOCKED_PLAN', 'Будущее действие нельзя перенести в зафиксированное прошлое')
        if matches[0] in timings and timings[matches[0]] != timing:
            raise PlannerError('CALENDAR_REQUEST_AMBIGUOUS', 'Разные правки одного исходного задания несовместимы')
        timings[matches[0]] = timing
    revised = revise_program_times(DataProduct.from_dict(raw), name=name, timings=timings)
    revised.provenance['calendar_overlay'] = {'source': source, 'changes': changes}
    return revised
