"""Windowed plots of recorded values associated with the selected run and schedule."""

import math

from planner.domain import ArtifactRef, DynamicConstraintFeedback, PlanEvaluation, TwinRunResult
from planner.domain.run_outputs import recorded_output
from planner.errors import PlannerError
from planner.runtime.telemetry import telemetry_fields, telemetry_points


def window_groups(points, start, end, bins=320, *, offset=0, limit=8):
    """Bound the output per group even for unsorted or very dense file-backed samples."""
    from aps_app.projects.calendar_axes import axis_ticks
    groups, indices = {}, {}
    minimum, maximum = math.inf, -math.inf
    for order, (key, metadata, t, value) in enumerate(points):
        if not start <= t <= end:
            continue
        if value is not None:
            minimum, maximum = min(minimum,value), max(maximum,value)
        index = indices.setdefault(key, len(indices))
        if not offset <= index < offset + limit:
            continue
        bucket = min(bins-1, int((t-start)/(end-start)*bins))
        _, buckets = groups.setdefault(key, (metadata['label'], {}))
        samples, gaps = buckets.setdefault(bucket, ([], []))
        point = (t, order, value)
        if value is None:
            if not gaps:
                gaps.extend([point,point])
            else:
                gaps[0],gaps[1] = min(gaps[0],point),max(gaps[1],point)
        elif not samples:
            samples.extend([point]*4)
        else:
            if point < samples[0]: samples[0] = point
            if value < samples[1][2]: samples[1] = point
            if value > samples[2][2]: samples[2] = point
            if point > samples[3]: samples[3] = point
    rows = []
    for label,buckets in groups.values():
        retained = []
        for _,(samples,gaps) in sorted(buckets.items()):
            for t,order,value in sorted(set(samples+gaps)):
                # A mixed reduction bin may contain further missing readings.
                # Isolate retained points between its first/last documented gap.
                between = gaps and value is not None and gaps[0][:2] < (t,order) < gaps[-1][:2]
                if between: retained.append((t,None))
                retained.append((t,value))
                if between: retained.append((t,None))
        rows.append({'label':label,'points':retained})
    return {'groups':rows, 'axis':axis_ticks(minimum,maximum,pad=True,count=4), 'next_offset':offset + limit if len(indices)>offset + limit else None}


def saved_rows(store, project_id, owner, key):
    refs = owner.get('payload_refs', {}) if isinstance(owner, dict) else owner.payload_refs
    raw_ref = refs.get(key)
    if raw_ref is None:
        return owner.get(key, []) if isinstance(owner, dict) else getattr(owner, key)
    ref = raw_ref if isinstance(raw_ref, ArtifactRef) else ArtifactRef.from_dict(raw_ref)
    def stream():
        import ijson
        with store.artifact_path(project_id, ref).open('rb') as handle:
            yield from ijson.items(handle, 'item', use_float=True)
    return stream()


def channels(project, publications, job, output, plan, step):
    yield 'plan', 'План', plan, plan, 'state_trace'
    _, selected = recorded_output(project, publications, output, operation=job['operation'], step=step)
    twins = []
    if isinstance(selected, PlanEvaluation) and selected.twin is not None:
        twins.append(selected.twin)
    else:
        for item in project.get_item(job['id']).provenance.get('outputs', []):
            name = item.get('name')
            if name not in publications:
                continue
            twin = project.get_item(name)
            if (isinstance(twin, TwinRunResult) and twin.fingerprint()==item.get('fingerprint')
                    and twin.schedule.name==plan.name and twin.schedule.checked_hash==plan.checked_hash):
                twins.append(twin)
    for twin in twins:
        yield 'execution/'+twin.name, 'Исполнение', twin, twin, 'telemetry'
        if twin.feedback and (twin.feedback.resource_profiles or 'resource_profiles' in twin.feedback.payload_refs):
            yield 'resources/'+twin.name, 'Ресурсы исполнения', twin, twin.feedback, 'resource_profiles'
    feedback = plan.diagnostics.get('dynamic_feedback')
    if isinstance(feedback, DynamicConstraintFeedback):
        feedback = feedback.to_dict()
    if isinstance(feedback, dict) and (feedback.get('resource_profiles') or 'resource_profiles' in feedback.get('payload_refs', {})):
        yield 'resources', 'Ресурсы плана', plan, feedback, 'resource_profiles'


def project_series(project, publications, job, output, plan, step, field, start, end, *, store, group_offset=0, group_limit=8):
    start = 0. if start is None else start
    end = plan.scenario.horizon_s if end is None else end
    if not math.isfinite(start) or not math.isfinite(end) or start >= end:
        raise PlannerError('PAGE_INVALID','Нужен конечный положительный диапазон времени')
    if type(group_offset) is not int or group_offset < 0 or type(group_limit) is not int or not 1 <= group_limit <= 16:
        raise PlannerError('PAGE_INVALID', 'Страница содержит до 16 рядов')
    fields = []
    for source, title, entity, owner, trace_field in channels(project, publications, job, output, plan, step):
        if field is not None and not field.startswith(source+':'):
            continue
        rows = saved_rows(store, project.name, owner, trace_field)
        if field is None:
            for desc in telemetry_fields(entity, rows=rows):
                fields.append({'id': source+':'+desc['field'], 'label':desc['label'], 'unit':desc['unit'], 'source':title})
        else:
            desc, points = telemetry_points(entity, field[len(source)+1:], rows=rows, include_gaps=True)
            return {'field':field, 'label':desc['label'], 'unit':desc['unit'], 'range_s':[start,end],
                    **window_groups(points,start,end,offset=group_offset,limit=group_limit)}
    native = plan.diagnostics.get('gds_suitability', {})
    for i, series in enumerate(native.get('series', [])):
        key = 'gds-suitability:' + str(i)
        name = series['constraint'] + ' · ' + series['goal']
        if field is None:
            fields.append({'id':key, 'label':name, 'unit':'1', 'source':'Пригодность в поиске GDS'})
        elif field == key:
            points = ((name, {'label':name}, t, v) for t,v in series['points'])
            return {'field':key,'label':name,'unit':'1','range_s':[start,end],'partial':native.get('partial',False),
                    **window_groups(points,start,end,offset=group_offset,limit=group_limit)}
    report = plan.diagnostics.get('soft_constraints',{})
    for index, row in enumerate(report.get('rules',[]) if isinstance(report,dict) else []):
        samples = row.get('samples',[])
        if not samples:
            continue
        key = 'suitability:'+str(index)
        if field is None:
            fields.append({'id':key,'label':row['constraint_name'],'unit':'1','source':'Пригодность выбранных действий'})
        elif field == key:
            points = ((row['constraint_name'], {'label':row['constraint_name']}, s['time_s'],s['value']) for s in samples)
            return {'field':field,'label':row['constraint_name'],'unit':'1','range_s':[start,end],
                    **window_groups(points,start,end,offset=group_offset,limit=group_limit)}
    if field is not None:
        raise PlannerError('PLOT_EMPTY','В выбранном результате нет такого ряда')
    return {'fields':fields, 'external_sources':[]}
