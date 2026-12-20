"""Resource/time projections and versioned overlays of immutable MSB job results."""

import json
import math
from itertools import accumulate

from planner.domain import PlanEvaluation, ScheduleCandidate
from planner.errors import PlannerError
from .comparison import compare as compare, forecast_starts


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def window(plan, source, *, start_s=None, end_s=None, offset=0, limit=100, world=None, executed=(), trace=None, participants=()):
    from planner.authoring import calendar_locked_actions
    from planner.runtime.telemetry.schedule_activities import ActivityProjection, drive_intervals, participant_intervals, visible_activities
    from aps_app.projects.calendar.axes import axis_ticks, clock_ticks, utc_labels
    from aps_app.projects.calendar.solver import solver_metadata
    horizon = plan.snapshot.horizon_s
    start = 0. if start_s is None else start_s
    end = horizon if end_s is None else end_s
    if not finite(start) or not finite(end) or start >= end or not 1 <= limit <= 100 or offset < 0:
        raise PlannerError('PAGE_INVALID', 'Нужен конечный интервал и страница до 100 действий')
    from aps_app.projects.results.observations import request_goals, sessions
    visits = {a.name: (n, rid) for n, rid, a in sessions(plan, request_goals(plan))}
    roles = ActivityProjection(plan, world, executed)
    locked = calendar_locked_actions(plan)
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
        number, request = visits.get(action.name, (None, None))
        rows.append(dict(id=action.name, request_id=request, session_number=number, goal=action.goal_id, target=action.target_id, kind=action.kind,
                         start_s=action.start_s, duration_s=action.duration_s, resources=action.resources,
                         activities=roles.project(action), target_label=roles.targets.get(action.target_id,action.target_id),
                         block_id=action.block_id,
                         locked=action.name in locked,
                         windows=[[w.start_s, w.end_s] for w in goal.windows if w.start_s < end and w.end_s > start] if goal else []))
    density = [{'start_s': start + i*width, 'end_s': min(end, start+(i+1)*width), 'actions': active}
               for i, active in enumerate(accumulate(changes[:-1])) if active] if matched > limit else []
    keys = {a['id'] for a in rows}
    boundary = [{'action_id': item['action_id'], 'station_id': item.get('station_id'), 'time_s': item.get('time_s'),
                 'entry_state': item['entry_state']} for item in plan.state_trace
                if isinstance(item, dict) and item.get('action_id') in keys and 'entry_state' in item]
    diagnostics = {k: plan.diagnostics[k] for k in ('check_level','search_window_s','planning_quantum_s','gds_grid_cells',
                   'gds_counters','stop_reason','iterations','solver_calls') if k in plan.diagnostics}
    origin, search, engine = solver_metadata(plan)
    capabilities = engine.get('capabilities', {}) if isinstance(engine, dict) else {}
    if isinstance(engine, dict):
        diagnostics['solver_methods'] = capabilities.get('solver_methods',[])
        diagnostics['engine'] = {k:engine[k] for k in ('name','plugin_version','implementation_digest') if k in engine}
    clock = clock_ticks(plan.snapshot.epoch_utc,start,end)
    instants = utc_labels(plan.snapshot.epoch_utc, clock + [row['start_s'] for row in rows])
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
    quantum = search.get('quantum_s')
    if finite(quantum) and quantum > 0:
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
    displayed = {part['actor'] for row in rows for part in row['activities']}
    displayed.update(move['actor'] for move in movements)
    return {'resource_labels':{key:roles.labels.get(key,key) for key in displayed},
            'local_window':capabilities.get('local_window') is True,
            'global_repair':capabilities.get('global_repair') is not False,
            'drive_intervals':movements, 'solver_origin':origin,
            'source': source, 'matched':matched, 'density':density, 'diagnostics': diagnostics, 'entry_states': boundary[:100], 'entry_state_count': len(boundary), 'epoch_utc': plan.snapshot.epoch_utc, 'time_scale': plan.snapshot.time_scale,
            'time_axis':axis_ticks(start,end,count=6,locations=clock if len(clock)>1 else None),
            'clock_ticks_s':clock, 'clock_ticks_utc':instants[:len(clock)], 'horizon_s': horizon, 'quantum_s':plan.snapshot.time_quantum_s, 'scheduler_id': plan.snapshot.profile.scheduler, 'program_source': (plan.snapshot.provenance.get('system_program') or {}).get('system_name'),
            'status': plan.status, 'recalculate': plan.provenance.get('calendar_overlay', {}).get('recalculate', []),
            'checked_hash': plan.checked_hash, 'actions': rows,
            'next_offset': offset + limit if matched > offset + limit else None,
            'violations': [v.to_dict() for v in plan.violations[:100]], 'violation_count': len(plan.violations),
            'repair_receipt': plan.diagnostics.get('repair_receipt')}


def outputs(project, publications, output, operation):
    from planner.domain import OptimizationResult
    from planner.domain.jobs.run_outputs import optimization_plans, recorded_output
    from planner.workflow import FORMAT
    stages = {}
    if getattr(output, 'format_id', None) == FORMAT:
        definition = output.provenance.get('definition')
        stages = (definition.get('steps') if isinstance(definition, dict) else getattr(definition, 'steps', None)) or {}
        steps = [key for key, row in output.data.get('steps', {}).items() if row.get('status') == 'COMPLETE'
                 and isinstance(row.get('output'), dict) and isinstance(row['output'].get('value', row['output']), dict)
                 and row['output'].get('value', row['output']).get('type') in ('ScheduleCandidate', 'PlanEvaluation', 'OptimizationResult')]
    else:
        steps = [None] if isinstance(output, (ScheduleCandidate, PlanEvaluation, OptimizationResult)) else []
    for step in steps:
        _, value = recorded_output(project, publications, output, operation=operation, step=step)
        typ = value.get('type') if isinstance(value, dict) else type(value).__name__
        source = {'step': step}
        stage = stages.get(step) if isinstance(stages, dict) else None
        if isinstance(stage, dict) and isinstance(stage.get('operation'), str):
            source['operation'] = stage['operation']
        if typ == 'OptimizationResult':
            for variant, point in optimization_plans(value):
                yield {**source, 'variant': variant, 'name': point['schedule'],
                       'objectives': point.get('objectives', {}), 'units': point.get('objective_units', {}),
                       'available': point['schedule'] in publications}
        else:
            yield {**source, 'name': value['name'] if isinstance(value, dict) else value.name}

def selection(service, project_id, job_id, actor, branch, step, variant, *, include_blocks, revision=None):
    """Keep the original world pinned to the run. Resolve newly selected blocks in the editing branch."""
    if not isinstance(job_id, str) or not isinstance(branch, str) or any(
            v is not None and not isinstance(v, str) for v in (step, variant, revision)):
        raise PlannerError('CALENDAR_ACTION_REQUIRED', 'Выберите расчёт и действие')
    plan, source = service.read_job(project_id, job_id, actor, calendar=True, step=step, variant=variant)
    stamp = plan.snapshot.provenance.get('system_program')
    if stamp:
        snapshot = service.read(project_id, branch, actor, revision=source['revision'])['project']
        return plan, source, snapshot['items'].get(stamp['system_name']), None
    blocks = None
    if include_blocks:
        snapshot = service.read(project_id, branch, actor, revision=revision)['project']
        blocks = {key:item for key,item in snapshot['items'].items() if item['type'] == 'PlanNode'}
    return plan, source, None, blocks


def _uses_blocks(changes):
    return any(isinstance(c, dict) and isinstance(c.get('insert'), dict) and 'block_name' in c['insert']
               for c in changes)


def slots(service, project_id, job_id, actor, branch, step, variant):
    from planner.authoring import schedule_slots
    plan, _, program, blocks = selection(service, project_id, job_id, actor, branch, step, variant, include_blocks=True)
    used = set(plan.goals.items).union(a.name for a in plan.actions)
    used.update(block.name for block in plan.blocks)
    if program:
        used.update(row['id'] for key in ('observations', 'transfers') for row in program['data'][key])
    return dict(slots=schedule_slots(plan, program=program, blocks=blocks), used_ids=sorted(used))


def download(service, project_id, job_id, actor, *, branch, step, changes, movable=None, variant=None, readable=False):
    from planner.authoring import export_schedule
    if not isinstance(changes, list):
        raise PlannerError('CALENDAR_EDITS_REQUIRED', 'Укажите список правок')
    plan, source, program, blocks = selection(service, project_id, job_id, actor, branch, step, variant,
                                               include_blocks=_uses_blocks(changes))
    data = export_schedule(plan, program=program, blocks=blocks, source=source, changes=changes, movable=movable)
    # Python clients retain the original compact transfer; the browser requests a readable file.
    content = json.dumps(json.loads(data), ensure_ascii=False, indent=2) + '\n' if readable else data.decode('utf-8')
    return dict(content=content, source=source)


def preview(service, project_id, job_id, actor, *, branch, step, action_id, changes, variant=None, forecast=False):
    from planner.authoring import preview_reschedule
    if not isinstance(action_id, str) or not isinstance(changes, list):
        raise PlannerError('CALENDAR_ACTION_REQUIRED', 'Выберите действие')
    plan, _, program, blocks = selection(service, project_id, job_id, actor, branch, step, variant,
                                               include_blocks=_uses_blocks(changes))
    result = preview_reschedule(plan, program=program, blocks=blocks, action_id=action_id, changes=changes)
    if forecast is True and result['starts']:
        return forecast_starts(plan, program, blocks, action_id, changes, result)
    return result


def revised_program(plan, program, source, name, changes, movable=None):
    from planner.authoring import revise_observations
    revised = revise_observations(plan, program, name=name, changes=changes, movable=movable)
    revised.provenance['calendar_overlay'] = {'source': source, 'changes': changes, 'movable': movable}
    return revised


def imported_draft(plan, program, content, blocks):
    from planner.authoring import import_schedule
    try:
        imported = import_schedule(plan, content.encode('utf-8'), program=program, blocks=blocks)
    except UnicodeError as error:
        raise PlannerError('SCHEDULE_ENCODING_INVALID', 'Нужен файл расписания в UTF-8') from error
    # The editor may only have one page. Give it complete intervals even for a lock-only change.
    by_id = {a.name:a for a in plan.actions}
    for row in imported['changes']:
        if 'insert' in row:
            if 'goal_id' in row['insert']:
                row['patch'].setdefault('duration_s', plan.goals.get(row['insert']['goal_id']).duration_s)
        else:
            action = by_id[row['action_id']]
            row['patch'].setdefault('start_s', action.start_s)
            row['patch'].setdefault('duration_s', action.duration_s)
    if program and imported['movable'] is None:
        imported['movable'] = []
    return imported
