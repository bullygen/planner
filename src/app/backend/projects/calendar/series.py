"""Windowed plots of recorded values associated with the selected run and schedule."""

import math
from collections import Counter
from dataclasses import dataclass

from planner.domain import ArtifactRef, DataProduct, DynamicConstraintFeedback, PlanEvaluation, SyntheticDataset, TwinRunResult
from planner.domain.jobs.run_outputs import recorded_output
from planner.errors import PlannerError
from planner.runtime.telemetry import telemetry_fields, telemetry_points


@dataclass
class _LineWindow:
    label: str
    before: tuple | None = None
    first: tuple | None = None
    last: tuple | None = None
    after: tuple | None = None

    def observe(self, point, start, end):
        if point[0] < start:
            if self.before is None or point > self.before:
                self.before = point
        elif point[0] > end:
            if self.after is None or point < self.after:
                self.after = point
        else:
            if self.first is None or point < self.first:
                self.first = point
            if self.last is None or point > self.last:
                self.last = point

    @staticmethod
    def edge(boundary, left, right):
        # Only axis limits use clipped geometry. The curve carries original samples.
        if not left or not right or not left[0] < boundary < right[0] or left[2] is None or right[2] is None:
            return None
        fraction = (boundary-left[0])/(right[0]-left[0])
        if (left[2] >= 0) == (right[2] >= 0):
            return left[2] + fraction*(right[2]-left[2])
        return (1-fraction)*left[2] + fraction*right[2]


def window_groups(points, start, end, bins=320, *, offset=0, limit=8, line_context=False):
    """Bound the output per group even for unsorted or very dense file-backed samples."""
    from aps_app.projects.calendar.axes import axis_ticks
    groups, indices, edges = {}, {}, {}
    resources = {}
    minimum, maximum = math.inf, -math.inf
    for order, (key, metadata, t, value) in enumerate(points):
        station=metadata.get('station_id') or metadata.get('resource_id')
        if isinstance(station,str) and station:
            resources[key]=station
        point = (t, order, value)
        if line_context:
            if key not in edges:
                edges[key] = _LineWindow(metadata['label'])
            edges[key].observe(point, start, end)
        if not line_context and not start <= t <= end:
            continue
        index = indices.setdefault(key, len(indices))
        if not start <= t <= end:
            continue
        if value is not None:
            minimum, maximum = min(minimum,value), max(maximum,value)
        if not offset <= index < offset + limit:
            continue
        bucket = min(bins-1, int((t-start)/(end-start)*bins))
        _, buckets = groups.setdefault(key, (metadata['label'], {}))
        samples, gaps = buckets.setdefault(bucket, ([], []))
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
    if line_context:
        for key, edge in edges.items():
            left = edge.edge(start, edge.before, edge.first or edge.after)
            right = edge.edge(end, edge.last or edge.before, edge.after)
            for visible_value in (left, right):
                if visible_value is not None:
                    minimum, maximum = min(minimum,visible_value), max(maximum,visible_value)
            if offset <= indices[key] < offset+limit and (left is not None or right is not None):
                groups.setdefault(key,(edge.label,{}))
    rows = []
    for key,(label,buckets) in sorted(groups.items(),key=lambda item:indices[item[0]]):
        retained = []
        edge = edges.get(key)
        if edge and edge.before and (not edge.first or edge.first[0]>start):
            retained.append((edge.before[0],edge.before[2]))
        for _,(samples,gaps) in sorted(buckets.items()):
            for t,order,value in sorted(set(samples+gaps)):
                # A mixed reduction bin may contain further missing readings.
                # Isolate retained points between its first/last documented gap.
                between = gaps and value is not None and gaps[0][:2] < (t,order) < gaps[-1][:2]
                if between: retained.append((t,None))
                retained.append((t,value))
                if between: retained.append((t,None))
        if edge and edge.after and (not edge.last or edge.last[0]<end):
            retained.append((edge.after[0],edge.after[2]))
        rows.append({'label':label,'points':retained,**({'resource_id':resources[key]} if key in resources else {})})
    return {'groups':rows, 'axis':axis_ticks(minimum,maximum,pad=True,count=4), 'next_offset':offset + limit if len(indices)>offset + limit else None}


def saved_rows(store, project_id, owner, key):
    refs = owner.get('payload_refs', {}) if isinstance(owner, dict) else owner.payload_refs
    if key=='product_records':
        raw_ref=refs.get('data')
        if raw_ref is None:
            return owner.data.get('records',[])
        def product_stream():
            import ijson
            ref=raw_ref if isinstance(raw_ref,ArtifactRef) else ArtifactRef.from_dict(raw_ref)
            with store.artifact_path(project_id,ref).open('rb') as handle:
                yield from ijson.items(handle,'records.item',use_float=True)
        return product_stream()
    raw_ref = refs.get(key)
    if key=='final_state':
        def states():
            if raw_ref is None:
                state=owner.final_state
                if any(k in state for k in ('time_s','ready_s')):
                    yield state
                else:
                    for resource,values in state.items():
                        if isinstance(values,dict):
                            yield {'resource_id':resource,**values}
                        elif isinstance(values,list):
                            yield {resource:values}
            else:
                import ijson
                ref=raw_ref if isinstance(raw_ref,ArtifactRef) else ArtifactRef.from_dict(raw_ref)
                path=store.artifact_path(project_id,ref)
                # A top-level clock may occur after the measurements in a JSON object.
                # Inspect stream events without materializing the whole checkpoint.
                clock=None
                with path.open('rb') as handle:
                    for prefix,event,value in ijson.parse(handle,use_float=True):
                        if prefix in ('ready_s','time_s') and event=='number':
                            clock=value
                            if prefix=='time_s':
                                break
                with path.open('rb') as handle:
                    for resource,values in ijson.kvitems(handle,'',use_float=True):
                        if clock is not None and resource not in ('time_s','ready_s'):
                            yield {'time_s':clock,resource:values}
                        elif clock is None and isinstance(values,dict):
                            yield {'resource_id':resource,**values}
                        elif clock is None and isinstance(values,list):
                            yield {resource:values}
        return states()
    if raw_ref is None:
        return owner.get(key, []) if isinstance(owner, dict) else getattr(owner, key)
    ref = raw_ref if isinstance(raw_ref, ArtifactRef) else ArtifactRef.from_dict(raw_ref)
    def stream():
        import ijson
        with store.artifact_path(project_id, ref).open('rb') as handle:
            yield from ijson.items(handle, 'item', use_float=True)
    return stream()


def channels(project, publications, job, output, plan, step, *, participants=False):
    yield 'plan', 'План', plan, plan, 'state_trace'
    _, selected = recorded_output(project, publications, output, operation=job['operation'], step=step)
    twins = []
    instrument_data = []
    if isinstance(selected, PlanEvaluation) and selected.twin is not None:
        twins.append(selected.twin)
    for item in project.get_item(job['id']).provenance.get('outputs', []):
        name=item.get('name')
        if name not in publications:
            continue
        obj=project.get_item(name)
        if isinstance(obj,SyntheticDataset) and plan.checked_hash and obj.fingerprint()==item.get('fingerprint'):
            if obj.schedule_hash==plan.checked_hash:
                yield 'measurements/'+name,'Научные измерения',obj,obj,'records'
            elif obj.provenance.get('instrument_measurement'):
                instrument_data.append(obj)
        if isinstance(obj,DataProduct) and plan.checked_hash and (obj.provenance.get('schedule_hash') or obj.data.get('schedule_hash'))==plan.checked_hash and obj.fingerprint()==item.get('fingerprint'):
            yield 'product/'+name,'Продукт данных',obj,obj,'product_records'
        if (isinstance(obj,TwinRunResult) and obj.schedule.name==plan.name and obj.schedule.checked_hash==plan.checked_hash
                and not any(t.name==name for t in twins) and obj.fingerprint()==item.get('fingerprint')):
            if plan.checked_hash is None:
                from planner.domain.plans import schedule_hash
                if schedule_hash(obj.schedule)!=schedule_hash(plan):
                    continue
            twins.append(obj)
    parents = {twin.name:twin for twin in twins}
    for dataset in instrument_data:
        source = dataset.provenance['instrument_measurement']
        parent = parents.get(source.get('source_execution_name'))
        if parent is None or source.get('analysis_schedule_hash') != dataset.schedule_hash:
            continue
        ref = source.get('input_ref')
        native_hash = (parent.provenance.get('model_results',{}).get(ref,{}) or {}).get('schedule_hash') if ref else plan.checked_hash
        if not native_hash or source.get('source_schedule_hash') != native_hash or source.get('common_schedule_hash',plan.checked_hash)!=plan.checked_hash:
            continue
        title = source.get('definition',{}).get('title') or source['instrument_id']
        yield 'measurements/'+dataset.name,'Измерения, '+title,dataset,dataset,'records'
    for i,twin in enumerate(twins,1):
        suffix=', модель '+str(i) if len(twins)>1 else ''
        yield 'execution/'+twin.name, 'Исполнение'+suffix, twin, twin, 'telemetry'
        if twin.final_state or 'final_state' in twin.payload_refs:
            yield 'final/'+twin.name,'Состояние в конце исполнения'+suffix,twin,twin,'final_state'
        if twin.feedback and (twin.feedback.resource_profiles or 'resource_profiles' in twin.feedback.payload_refs):
            yield 'resources/'+twin.name, 'Ресурсы исполнения'+suffix, twin, twin.feedback, 'resource_profiles'
        if participants and twin.provenance.get('model_results'):
            # Resolve only immutable children published with this job. The common twin
            # carries no copies of their raw telemetry. saved_rows streams lazy payloads.
            outputs = {row['name']: row for row in project.get_item(job['id']).provenance.get('outputs', [])}
            for model, receipt in twin.provenance['model_results'].items():
                name = receipt['name']
                child = project.get_item(name) if name in publications and name in outputs else None
                if not (isinstance(child, TwinRunResult) and child.fingerprint() == outputs[name].get('fingerprint')
                        and child.schedule.checked_hash == receipt['schedule_hash']):
                    raise PlannerError('SYSTEM_SCIENCE_EXECUTION_MISSING', 'Нет опубликованного исполнения модели', input_ref=model)
                yield 'execution/'+name, 'Исполнение, '+model, child, child, 'telemetry'
                if child.feedback and (child.feedback.resource_profiles or 'resource_profiles' in child.feedback.payload_refs):
                    yield 'resources/'+name, 'Ресурсы, '+model, child, child.feedback, 'resource_profiles'
    feedback = plan.diagnostics.get('dynamic_feedback')
    if isinstance(feedback, DynamicConstraintFeedback):
        feedback = feedback.to_dict()
    if isinstance(feedback, dict) and (feedback.get('resource_profiles') or 'resource_profiles' in feedback.get('payload_refs', {})):
        yield 'resources', 'Ресурсы плана', plan, feedback, 'resource_profiles'


def carrier_titles(world):
    if not world:
        return {}
    carriers = {c['id']: c.get('title') or c['id'] for c in world['components'] if 'carrier' in c.get('roles', ())}
    by_model = {}
    for binding in world.get('model_bindings', ()):
        carrier = binding['component_id']
        if carrier in carriers:
            by_model.setdefault(binding['input_ref'], set()).add(carrier)
    names = {model: carriers[next(iter(ids))] for model, ids in by_model.items() if len(ids) == 1}
    counts = Counter(names.values())
    return {model: title if counts[title] == 1 else f'{title}, {model}' for model, title in names.items()}


def instrument_title(world, measurement, carrier):
    instrument = measurement['instrument_id']
    title = measurement.get('definition', {}).get('title') or instrument
    if world:
        bindings = {b['component_id'] for b in world.get('model_bindings', ())
                    if b['input_ref'] == measurement.get('input_ref') and b['object_id'] == 'instrument:' + instrument}
        if len(bindings) == 1:
            component = next(iter(bindings))
            labels = {c['id']: c.get('title') or c['id'] for c in world['components']}
            title = labels.get(component, title)
            mount = next((m for m in world.get('mounts', ()) if m['instrument_id'] == component), None)
            if mount:
                carrier = labels.get(mount['carrier_id'], carrier)
    title = title.replace(' \u00b7 ', ', ')
    return f'{title}, {carrier}' if carrier and carrier not in title.split(', ') else title


def project_series(project, publications, job, output, plan, step, field, start, end, *, store, world=None, group_offset=0, group_limit=8, line_context=False, constraint_goal=None, constraint_action=None):
    start = 0. if start is None else start
    end = plan.scenario.horizon_s if end is None else end
    if not math.isfinite(start) or not math.isfinite(end) or start >= end:
        raise PlannerError('PAGE_INVALID','Нужен конечный положительный диапазон времени')
    if type(group_offset) is not int or group_offset < 0 or type(group_limit) is not int or not 1 <= group_limit <= 16:
        raise PlannerError('PAGE_INVALID', 'Страница содержит до 16 рядов')
    def samples(points):
        return window_groups(points,start,end,offset=group_offset,limit=group_limit,line_context=line_context)

    from planner.physics.telemetry.spatial import station_rows, geographic_zones
    from planner.physics.telemetry import position_series
    spatial=['map'] if field is None and (next(station_rows(plan),None) is not None or geographic_zones(plan)['features']) else []
    fields, baseline_datasets = [], []
    titles = carrier_titles(world)
    for source, title, entity, owner, trace_field in channels(project, publications, job, output, plan, step, participants=True):
        from aps_app.projects.calendar import channels as raw
        if field is None and trace_field == 'records' and entity.provenance.get('format_id') == 'array-point-visibility-1.0':
            baseline_datasets.append(entity.name)
        prefix=source+'/values:'
        if field is not None and not (field.startswith(source+':') or field.startswith(prefix)):
            continue
        if field is None and trace_field=='telemetry':
            if 'orbit' not in spatial and position_series(entity, plan.scenario):
                spatial.append('orbit')
            if 'map' not in spatial and world and next(station_rows(entity.schedule),None) is not None:
                spatial.append('map')
        rows = saved_rows(store, project.name, owner, trace_field)
        units=raw.published_units(entity)
        if trace_field=='records':
            rows=raw.measurement_rows(rows,units)
        raw_only=trace_field in ('records','product_records','final_state')
        role='Состояние построенного плана' if source=='plan' else 'Измерения L4' if trace_field=='records' else 'Результат проверки или исполнения'
        if field is None:
            first_field = len(fields)
            extra={}
            observed=raw.discover(rows,prefix,title,role,units,extra)
            if raw_only:
                for _ in observed:
                    pass
            else:
                for desc in telemetry_fields(entity, rows=observed):
                    key=desc['field']
                    fields.append({'id':source+':'+key,'label':desc['label'],'unit':units.get(key,desc['unit']),'source':title,'role':role})
                    extra.pop(((key,),'number'),None)
                    extra.pop(((key,None),'number'),None)
            fields.extend(extra.values())
            if isinstance(entity, TwinRunResult):
                model = entity.schedule.scenario.provenance.get('system_program', {}).get('input_ref')
                if model:
                    for entry in fields[first_field:]:
                        entry.update(input_ref=model, participant_title=titles.get(model, model))
            elif isinstance(entity, SyntheticDataset) and isinstance(entity.provenance.get('instrument_measurement'),dict):
                selection = entity.provenance['instrument_measurement']
                model = selection.get('input_ref')
                if isinstance(selection.get('instrument_id'),str) and (model is None or isinstance(model,str)):
                    subject = instrument_title(world, selection, titles.get(model, model))
                    for entry in fields[first_field:]:
                        entry.update(instrument_id=selection['instrument_id'], input_ref=model, participant_title=subject)
        elif field.startswith(prefix):
            kind,_,identity=field[len(prefix):].partition('/')
            if kind not in ('switch','number','category'):
                raise PlannerError('PLOT_EMPTY','Неизвестный тип ряда')
            path=raw.parse_path(identity)
            return {'field':field,'label':raw.label(path),'range_s':[start,end],
                    **raw.sample_channel(rows,path,kind=kind,reduce=samples,
                        timed_exposures=trace_field=='records' and (units.get('intervals_s')=='s' or
                            units.get('scan_start_s')=='s' and units.get('scan_end_s')=='s' or
                            units.get('start_s')=='s' and units.get('end_s')=='s'),
                        usable_intervals=trace_field=='records' and units.get('exposure_s')=='s')}
        else:
            desc, points = telemetry_points(entity, field[len(source)+1:], rows=rows, include_gaps=True)
            return {'field':field, 'label':desc['label'], 'unit':desc['unit'], 'range_s':[start,end],
                    **samples(points)}
    view=plan.diagnostics.get('gds_search_view') or {}
    for resource in view.get('resources',[]):
        key='gds-capacity:'+str(resource['index'])
        if resource['capacity'] is None:
            continue
        label=resource['name']
        desc={'id':key,'label':label,'unit':'ед. ресурса','source':'Предел ресурса GDS','role':'Вход поиска'}
        if field is None:
            fields.append(desc)
        elif field==key:
            low,high=plan.diagnostics.get('search_window_s',[0.,plan.scenario.horizon_s])
            values=((label,{'label':label},t,resource['capacity']) for t in (low,high))
            return {**desc,'field':key,'range_s':[start,end],**samples(values)}
    physical=plan.diagnostics.get('gds_visibility') or {}
    for i, series in enumerate(physical.get('series',[])):
        if constraint_goal is not None and series['goal']!=constraint_goal:
            continue
        key='gds-visibility:'+str(i)
        label='Запас над горизонтом, '+series['constraint']+', '+series['goal']
        if field is None:
            fields.append({'id':key,'label':label,'unit':'°','source':'Проверка видимости GDS','role':'Вход поиска','constraint_goals':[series['goal']]})
        elif field==key:
            values=((label,{'label':label},t,v) for t,v in series['points'])
            return {'field':key,'label':label,'unit':'°','range_s':[start,end],**samples(values)}
    native = plan.diagnostics.get('gds_suitability', {})
    from aps_app.projects.calendar.solver import rule_sources
    sources=rule_sources(plan)
    for i, series in enumerate(native.get('series', [])):
        if series.get('source') == 'slot_weight':
            continue
        if constraint_goal is not None and series['goal']!=constraint_goal:
            continue
        key = 'gds-suitability:' + str(i)
        name = sources.get(series['constraint'],{}).get('name',series['constraint']) + ', ' + series['goal']
        hard=series.get('source')=='hard_predicate'
        if field is None:
            fields.append({'id':key, 'label':name, 'unit':'1', 'source':'Жёсткое условие GDS' if hard else 'Пригодность в поиске GDS',
                           'role':'Вход поиска','constraint_goals':[series['goal']],'line_shape':'hv' if hard else 'linear'})
        elif field == key:
            points = ((name, {'label':name}, t, v) for t,v in series['points'])
            data=samples(points)
            if hard and data['groups']:
                data['axis']={'range':[-.07,1.07],'values':[0.,1.],'labels':['0','1'],'offset':0,'power':0,'note':''}
            return {'field':key,'label':name,'unit':'1','range_s':[start,end],'partial':native.get('partial',False),
                    **data}
    report = plan.diagnostics.get('soft_constraints',{})
    for index, row in enumerate(report.get('rules',[]) if isinstance(report,dict) else []):
        measurements = row.get('samples',[])
        action_goals={a.name:a.goal_id for a in plan.actions}
        if constraint_action is not None or constraint_goal is not None:
            measurements=[s for s in measurements if (constraint_action is None or s.get('action_id')==constraint_action)
                          and (constraint_goal is None or action_goals.get(s.get('action_id'))==constraint_goal)]
        if not measurements:
            continue
        key = 'suitability:'+str(index)
        if field is None:
            fields.append({'id':key,'label':row['constraint_name'],'unit':'1','source':'Пригодность выбранных действий','role':'Оценка после поиска','constraint_goals':sorted({action_goals[s['action_id']] for s in measurements if s.get('action_id') in action_goals})})
        elif field == key:
            points = ((row['constraint_name'], {'label':row['constraint_name']}, s['time_s'],s['value']) for s in measurements)
            return {'field':field,'label':row['constraint_name'],'unit':'1','range_s':[start,end],
                    **samples(points)}
    if field is not None:
        raise PlannerError('PLOT_EMPTY','В выбранном результате нет такого ряда')
    return {'fields':fields, 'external_sources':[], 'spatial':spatial, 'baseline_datasets':baseline_datasets}
