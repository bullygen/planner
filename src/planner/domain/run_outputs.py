"""Resolve a recorded result without executing the source job or hydrating telemetry."""

from planner.errors import PlannerError


def recorded_output(project, publications, result, *, operation, step):
    from planner.runtime.pipelines import FORMAT as PIPELINE_RESULT
    if result is None or result.name not in publications:
        raise PlannerError('RUN_OUTPUT_UNAVAILABLE', 'У задания нет опубликованного объекта результата')
    owner = result
    if step is None:
        value = result
    else:
        if operation not in {'run_pipeline', 'run_training_pipeline'} or getattr(result, 'format_id', None) != PIPELINE_RESULT:
            raise PlannerError('RUN_STEP_UNAVAILABLE', 'Задание не содержит записанного результата графа')
        if 'data' in (result.payload_refs or {}):
            raise PlannerError('RUN_FIELD_EXTERNAL', 'Запись шагов находится во внешнем артефакте результата')
        row = result.data.get('steps', {}).get(step)
        if not row or row.get('status') != 'COMPLETE' or 'output' not in row:
            raise PlannerError('RUN_STEP_UNAVAILABLE', 'У этого шага нет завершённого выхода')
        output = row['output']
        if 'value' in output:
            value = output['value']
        else:
            name = output.get('name')
            if name not in publications:
                raise PlannerError('RUN_OUTPUT_UNAVAILABLE', 'Отсутствует опубликованная версия выхода шага')
            owner = project.get_item(name)
            if type(owner).__name__ != output.get('type') or owner.fingerprint() != output.get('fingerprint'):
                raise PlannerError('RUN_OUTPUT_MISMATCH', 'Опубликованный объект не совпал с записанным выходом шага')
            value = owner
    return owner, value


def optimization_plans(value):
    """Yield only actual front entries, keyed within the immutable optimizer output."""
    from planner.domain import OptimizationResult
    if isinstance(value, OptimizationResult):
        mode, results = value.mode, value.results
    elif isinstance(value, dict) and value.get('type') == 'OptimizationResult':
        mode, results = value.get('mode'), value.get('results', {})
    else:
        return
    if mode == 'pareto':
        fronts = [('', results)]
    elif mode == 'extrema':
        fronts = [(str(key), result) for key, result in results.items() if isinstance(result, dict)]
    else:
        return
    for criterion, result in fronts:
        prefix = '/' + criterion.replace('~', '~0').replace('/', '~1') if criterion else ''
        for index, row in enumerate(result.get('front', [])):
            if isinstance(row, dict) and isinstance(row.get('schedule'), str):
                yield prefix + '/front/' + str(index), row


def selected_plan(project, publications, result, operation, step, variant=None):
    from planner.domain import PlanEvaluation, ScheduleCandidate
    owner, value = recorded_output(project, publications, result, operation=operation, step=step)
    source = {'object': owner.name, 'publication_sha256': publications[owner.name]}
    if variant is not None:
        point = next((row for key, row in optimization_plans(value) if key == variant), None)
        if point is None or point['schedule'] not in publications:
            raise PlannerError('CALENDAR_VARIANT_UNAVAILABLE', 'Вариант или опубликованное расписание отсутствуют')
        value = project.get_item(point['schedule'])
        source.update(variant=variant, schedule_sha256=publications[value.name])
    if isinstance(value, PlanEvaluation):
        value = value.schedule
    if isinstance(value, dict) and value.get('type') == 'PlanEvaluation':
        value = value.get('schedule')
    if isinstance(value, dict) and value.get('type') == 'ScheduleCandidate':
        value = ScheduleCandidate.from_dict(value)
    if not isinstance(value, ScheduleCandidate):
        raise PlannerError('CALENDAR_PLAN_REQUIRED', 'Выберите конкретное расписание или вариант оптимизации')
    return value, {**source, 'plan': value.name, 'plan_fingerprint': value.fingerprint()}


def validate_calendar_changes(name, changes):
    from math import isfinite
    if not isinstance(name, str) or not name.strip() or len(name) > 200 or not isinstance(changes, list) or len(changes) > 100:
        raise PlannerError('INPUT_INVALID', 'Укажите название расписания и до 100 календарных правок')
    for change in changes:
        if (not isinstance(change, dict) or set(change) != {'action_id', 'patch'}
                or not isinstance(change['action_id'], str) or not isinstance(change['patch'], dict)
                or not change['patch'] or set(change['patch']) - {'start_s', 'duration_s', 'locked'}
                or ('locked' in change['patch'] and change['patch']['locked'] is not True)
                or not all(type(v) in (float, int) and abs(v) <= 1.7976931348623157e308 and isfinite(v) for k, v in change['patch'].items() if k != 'locked')
                or change['patch'].get('duration_s', 1) <= 0):
            raise PlannerError('INPUT_INVALID', 'Правка содержит ID, начало или положительную длительность в секундах')


def candidate(plan, *, source, name, changes):
    from planner.domain.plans import edit_schedule
    validate_calendar_changes(name, changes)
    if changes:
        if 'system_program' in plan.scenario.provenance or 'system_program' in plan.provenance:
            raise PlannerError('CALENDAR_PROGRAM_REQUIRED', 'Для скомпилированных целей измените исходную программу действий')
        result = edit_schedule(plan, changes, name=name)
    else:
        result = plan.clone()
        result.name = name
    result.provenance = {**result.provenance, 'calendar_overlay': {'source': source, 'changes': changes}}
    return result


def dependent_outputs(result, step):
    """Published downstream outputs for this recorded graph, in their original run."""
    from planner.runtime.pipelines import FORMAT, arguments, references
    if not step or getattr(result, 'format_id', None) != FORMAT:
        return []
    definition = result.provenance.get('definition', {})
    if hasattr(definition, 'to_dict'):
        definition = definition.to_dict()
    steps = definition.get('steps', {})
    known = set(steps)
    previous = None
    dependents = {}
    for identifier, raw in steps.items():
        after = raw.get('after', [])
        after = [after] if isinstance(after,str) else after
        obj = raw.get('obj', '@'+previous if previous else None)
        for dep in references([obj, arguments(raw)], known) | {x.removeprefix('@') for x in after}:
            dependents.setdefault(dep, []).append(identifier)
        previous = identifier
    seen, pending = set(), [step]
    while pending:
        for child in dependents.get(pending.pop(), []):
            if child not in seen:
                seen.add(child)
                pending.append(child)
    rows = result.data.get('steps', {})
    return [{'step': key, 'operation': steps[key]['operation'], 'name': rows[key]['output'].get('name')}
            for key in steps if key in seen and rows.get(key, {}).get('status') == 'COMPLETE'
            and isinstance(rows[key].get('output'), dict)]


def configure_recorded_schedule(planner, data):
    """Only derive a typed plan from a sealed job output in this project."""
    from planner.domain import RunManifest
    from planner.domain.publications import validate_publications
    if set(data) != {'type', 'name', 'from_run', 'changes'} or not isinstance(data['from_run'], dict):
        raise PlannerError('CONFIG_TYPE_FORBIDDEN', 'Для плана нужна ссылка на опубликованный результат')
    expected = data['from_run']
    if not isinstance(expected.get('job'), str) or (
            expected.get('step') is not None and not isinstance(expected['step'], str)):
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Нужна ссылка на задание и выход')
    project = planner.project
    if not any(item.name == expected['job'] for item in project.get_items()) and planner.artifact_store is not None:
        project = planner.artifact_store.open(project.name)
    publications = validate_publications(project)
    if expected['job'] not in publications:
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Исходное задание отсутствует среди публикаций')
    manifest = project.get_item(expected['job'])
    if not isinstance(manifest, RunManifest):
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Ссылка должна указывать на RunManifest')
    name = manifest.provenance.get('result_name')
    if name not in publications:
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Выход задания отсутствует среди публикаций')
    result = project.get_item(name)
    operation = manifest.pipeline.get('operation')
    plan, source = selected_plan(project, publications, result, operation, expected.get('step'), expected.get('variant'))
    source.update(job=manifest.name, step=expected.get('step'),
                  revision=manifest.provenance.get('experiment_revision', {}).get('revision'))
    if source != expected:
        raise PlannerError('CALENDAR_SOURCE_INVALID', 'Ссылка не совпадает с опубликованным выходом')
    derived = candidate(plan, source=source, name=data['name'], changes=data['changes'])
    inherited = plan.provenance.get('calendar_overlay', {}).get('recalculate', [])
    impacted = dependent_outputs(result, source['step']) if data['changes'] else []
    if impacted or inherited:
        derived.provenance['calendar_overlay']['recalculate'] = inherited + [
            {**row, 'job': manifest.name} for row in impacted if {**row, 'job': manifest.name} not in inherited]
    if planner.artifact_store is not None:
        from planner.domain import MissionProject
        from planner.domain.jobs import artifact_references
        from planner.domain.publications import record_publication
        from planner.storage.local_project_store import json_bytes
        # Ordinary MSB input state for an offline replay. Never use an uploaded
        # snapshot in place of the server's sealed job when authorizing a version.
        replay = MissionProject(name='calendar-source')
        names = {manifest.name, result.name, source['object']}
        if variant_name := source.get('plan'):
            if variant_name in publications:
                names.add(variant_name)
        for item_name in sorted(names):
            replay.add_item(project.get_item(item_name).clone())
            if record_publication(replay, replay.get_item(item_name)) != publications[item_name]:
                raise PlannerError('CALENDAR_SOURCE_INVALID', 'Не совпал хеш входа для replay')
        document = replay.to_dict()
        ref = planner.artifact_store.put_artifact(planner.project.name, json_bytes(document), role='calendar-replay-input')
        derived.provenance['calendar_replay'] = {'snapshot': ref.to_dict(),
            'artifacts': [item.to_dict() for item in artifact_references(document)]}
    return derived
