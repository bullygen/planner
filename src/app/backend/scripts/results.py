"""Resolve named analysis inputs from project revisions and published jobs."""

import base64
import re
from itertools import islice

from sqlalchemy import select

from aps_app.db.schema import jobs, submissions
from aps_app.scripts.spec import RESULT, reference
from planner.domain import ScheduleCandidate
from planner.domain.content import json_bytes, schema_fields
from planner.domain.jobs import artifact_references
from planner.domain.jobs.run_outputs import optimization_plans, recorded_output, resolve_plan
from planner.errors import PlannerError
from planner.workflow import FORMAT

_TITLES = {'run_pipeline': 'Расчёт', 'run_training_pipeline': 'Обучение', 'run_script': 'Скрипт',
           'schedule': 'Расписание', 'simulate': 'Моделирование', 'optimize': 'Оптимизация',
           'synthesize': 'Измерения', 'infer': 'Обработка данных', 'assess': 'Оценка'}


def label(text, default):
    if not isinstance(text, str) or re.search(r'[a-f0-9]{8}|sha256|верси|паспорт|passport|version|[\u2190-\u21ff]', text, re.I):
        return default
    return text.strip()[:100] or default


def _description(value):
    kind = value.get('type') if isinstance(value, dict) else type(value).__name__
    if kind == 'OptimizationResult':
        mode = value.get('mode') if isinstance(value, dict) else value.mode
        return {'pareto': 'Фронт Парето L1', 'extrema': 'Экстремумы L1',
                'sensitivity': 'Чувствительность L1'}.get(mode, 'Оптимизация L1')
    if kind == 'ScheduleCandidate':
        status = value.get('status') if isinstance(value, dict) else value.status
        return {'INFEASIBLE': 'Расписание с нарушениями', 'FEASIBLE': 'Допустимое расписание',
                'DRAFT': 'Черновик расписания'}.get(status, 'Расписание')
    return {'TwinRunResult': 'Исполнение модели L3', 'PlanEvaluation': 'Оценка расписания',
            'SyntheticDataset': 'Синтетические измерения', 'ScienceEvaluation': 'Научная оценка L4'}.get(kind, 'Весь результат')


def choices(project, publications, result, operation):
    """Offer completed steps, including scalar outputs and individual L1 decisions."""
    if result is None or result.name not in publications:
        return
    if operation == 'run_script' and getattr(result, 'format_id', None) == RESULT:
        for i, key in enumerate(result.data['outputs'], 1):
            ref = result.artifacts[key]
            kind = 'JSON' if ref.media_type == 'application/json' else 'Файл'
            yield dict(step=key, variant=None, title=label(key, f'Выход {i}'), description=kind,
                       size_bytes=ref.size_bytes)
        return
    steps = result.data.get('steps', {}) if getattr(result, 'format_id', None) == FORMAT else {None: None}
    for i, (step, row) in enumerate(steps.items(), 1):
        if row is not None and (row.get('status') != 'COMPLETE' or 'output' not in row):
            continue
        _, value = recorded_output(project, publications, result, operation=operation, step=step)
        title = label(step, f'Шаг {i}') if step else _TITLES.get(operation, 'Результат')
        kind = value.get('type') if isinstance(value, dict) else type(value).__name__
        yield dict(step=step, variant=None, title=title, description=_description(value),
                   has_catalogue=kind in ('ScheduleCandidate','PlanEvaluation'))
        for n, (key, point) in enumerate(optimization_plans(value), 1):
            if point['schedule'] not in publications:
                continue
            units = point.get('objective_units', {})
            metrics = ', '.join(f"{label(k, 'Критерий')} {v} {label(units.get(k), '')}".strip()
                                for k, v in point.get('objectives', {}).items() if type(v) in (float, int))
            yield dict(step=step, variant=key, has_catalogue=True, title=f'{title}, вариант {n}', description=metrics)


def _payloads(value):
    if isinstance(value, dict):
        yield from value.get('payload_refs', {}).values()
        opaque = schema_fields(value)
        for key, child in value.items():
            if key not in opaque and key != 'payload_refs':
                yield from _payloads(child)
    elif isinstance(value, list):
        for child in value:
            yield from _payloads(child)


def freeze_result(store, project, publications, result, operation, *, step, variant, inline=False):
    """Publish only the selected value and the external fields needed to read it."""
    script = operation == 'run_script' and getattr(result, 'format_id', None) == RESULT
    owner, value = recorded_output(project, publications, result, operation=operation, step=None if script else step)
    origin = {'publication_sha256': publications[owner.name], 'payloads': []}
    if variant is not None:
        if script:
            raise PlannerError('CALENDAR_VARIANT_UNAVAILABLE', 'Этот выход скрипта не содержит вариантов оптимизации')
        plan, source, point = resolve_plan(project, publications, owner, value, variant)
        value = {'point': point, 'schedule': plan.to_dict()}
        origin['schedule_sha256'] = source['schedule_sha256']
    elif script:
        if step not in result.data['outputs']:
            raise PlannerError('RUN_STEP_UNAVAILABLE', 'Выберите опубликованный выход программы')
        return result.artifacts[step], origin
    elif hasattr(value, 'to_dict'):
        value = value.to_dict()
    return _freeze(store, project.name, value, origin, inline)


def _freeze(store, project, value, origin, inline):
    origin['payloads'] = [ref.to_dict() for ref in artifact_references(list(_payloads(value)))]
    if inline:
        # Browser reads must not leave new artifacts in project storage.
        return json_bytes(value), origin
    for ref in origin['payloads']:
        store.artifact_path(project, reference(ref))
    return store.put_artifact(project, json_bytes(value), role='analysis-input'), origin


def _manual_schedules(snapshot):
    return {item.name: item for item in snapshot.get_items()
            if (isinstance(item, ScheduleCandidate) or getattr(item, 'format_id', None) == 'experiment-system-1.0')
            and isinstance(item.provenance.get('calendar_overlay'), dict)}


def _runs(project):
    return select(jobs.c.id, jobs.c.operation, jobs.c.object_name, jobs.c.created_at,
                  jobs.c.result_name, submissions.c.revision).join_from(
        jobs, submissions, jobs.c.id == submissions.c.job_id).where(
            submissions.c.project_id == project, jobs.c.project_id == project, jobs.c.status == 'COMPLETE',
            jobs.c.result_name.is_not(None))


def _output(projects, project, connection, job_id, revision=None):
    row = connection.execute(_runs(project).where(jobs.c.id == job_id)).mappings().first()
    if row is None:
        raise PlannerError('JOB_NOT_FOUND', 'Нет опубликованного расчёта в этом проекте')
    if revision is not None and row['revision'] != revision:
        raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Выбран другой расчёт проекта')
    snapshot, index = projects.published_view(project)
    return snapshot, index, snapshot.get_item(row['result_name']), row['operation']


def page(projects, project, connection, job_id, offset, limit, branch, *, actor=None):
    projects._page(limit, offset)
    manual = []
    project_bytes = 0
    if job_id is None:
        head = projects._branch(connection, project, branch)['head_revision']
        snapshot = projects._snapshot(project, projects._revision(connection, project, head))
        # The worker stages the revision even when the script reads only a result.
        project_bytes = sum(ref.size_bytes for ref in artifact_references(snapshot.to_dict()))
        schedules = _manual_schedules(snapshot)
        manual = [dict(manual_schedule=name, revision=head, title=label(name, f'Правка {i}'))
                  for i, name in enumerate(islice(schedules, offset, offset+limit+1), offset+1)]
        query = _runs(project).add_columns(submissions.c.user_id).order_by(jobs.c.created_at.desc(), jobs.c.id).offset(offset).limit(limit+1)
        rows = [dict(job_id=r.id, revision=r.revision, created_at=r.created_at, can_delete=r.user_id == actor,
                     title=label(r.object_name, _TITLES.get(r.operation, 'Расчёт'))) for r in connection.execute(query)]
        key = 'runs'
    else:
        rows = list(islice(choices(*_output(projects, project, connection, job_id)), offset, offset+limit+1))
        key = 'outputs'
    return {key: rows[:limit], 'manual_schedules': manual[:limit], 'project_input_bytes': project_bytes,
            'next_offset': offset+limit if max(len(rows), len(manual))>limit else None}


def file_selection(value):
    """A plain project name, or the exact selection the editor last saw."""
    if isinstance(value, str):
        return value, None
    if isinstance(value, dict) and set(value) == {'filename', 'sha256'}:
        if not isinstance(value['filename'], str) or not isinstance(value['sha256'], str):
            raise PlannerError('SCRIPT_INPUT_INVALID', 'Заново выберите входной файл')
        return value['filename'], value['sha256']


def resolve(projects, project, selected, inputs, base_revision, *, inline=False):
    if (not isinstance(inputs, dict) or not isinstance(selected, dict) or len(inputs)+len(selected)>64
            or inputs.keys() & selected.keys()):
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Задайте до 64 разных имён файлов и результатов')
    refs, origins = {}, {}
    named = {k: item for k, v in inputs.items() if (item := file_selection(v))}
    if inline and len(named) != len(inputs):
        raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Выберите файл по имени в проекте')
    with projects.database.transaction() as connection:
        if named:
            from aps_app.projects.inputs.uploads import registered_files
            catalog = registered_files(connection, project, [path for path, _ in named.values()])
            for key, (path, expected) in named.items():
                ref = catalog.get(path)
                if not ref:
                    raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Выберите файл из входов проекта')
                if expected is not None and expected != ref['sha256']:
                    raise PlannerError('REVISION_CONFLICT', 'Входной файл изменён. Выберите его заново')
                refs[key] = ref
        manual = None
        for name, spec in selected.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(spec, dict):
                raise PlannerError('SCRIPT_INPUT_INVALID', 'Укажите имя входа и выберите сохранённый результат')
            if set(spec) == {'manual_schedule', 'revision'}:
                if manual is None:
                    revision = projects._revision(connection, project, base_revision)
                    manual = _manual_schedules(projects._snapshot(project, revision))
                key = spec['manual_schedule']
                if spec['revision'] != base_revision or not isinstance(key, str) or key not in manual:
                    raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Заново выберите правку расписания из текущей ветви')
                refs[name], origins[name] = _freeze(projects.store, project, {'manual_schedule': manual[key].to_dict()}, spec.copy(), inline)
                continue
            if (set(spec) - {'job_id', 'revision', 'step', 'variant', 'catalogue'}
                    or type(spec.get('catalogue', False)) is not bool
                    or any(not isinstance(spec.get(key), str) or not spec[key] for key in ('job_id', 'revision'))
                    or any(spec.get(key) is not None and not isinstance(spec[key], str) for key in ('step', 'variant'))):
                raise PlannerError('SCRIPT_INPUT_INVALID', 'Укажите имя входа и выберите сохранённый результат')
            args = _output(projects, project, connection, spec['job_id'], spec['revision'])
            if spec.get('catalogue'):
                from aps_app.projects.calendar.series import channels
                from aps_app.projects.results.observations import pinned_world, report
                from planner.domain.jobs.run_outputs import recorded_output, resolve_plan
                snapshot, index, result, operation = args
                owner, value = recorded_output(snapshot, index, result, operation=operation, step=spec.get('step'))
                plan, source, _ = resolve_plan(snapshot, index, owner, value, spec.get('variant'))
                source.update(job=spec['job_id'], step=spec.get('step'), revision=spec['revision'])
                world = pinned_world(projects, connection, project, spec['revision'], plan)
                streams = channels(snapshot, index, spec['job_id'], value, plan)
                data = report(projects.store, project, plan, source, world, streams)
                refs[name], origin = _freeze(projects.store, project, data, source.copy(), inline)
            else:
                refs[name], origin = freeze_result(projects.store, *args, step=spec.get('step'), variant=spec.get('variant'), inline=inline)
            origins[name] = {**spec, **origin}
    return {**inputs, **refs}, origins


def browser_inputs(projects, project, revision, inputs, results):
    """Only send the chosen published bytes. No code, jobs or revision changes."""
    refs, origins = resolve(projects, project, results, inputs, revision, inline=True)
    remaining = 16 * 1024**2

    def encode(ref):
        nonlocal remaining
        remaining -= len(ref) if isinstance(ref, bytes) else ref.size_bytes
        if remaining < 0:
            raise PlannerError('SCRIPT_INPUT_INVALID', 'Для данных свыше 16 МиБ запустите скрипт на сервере')
        data = ref if isinstance(ref, bytes) else projects.store.read_artifact(project, ref)
        return base64.b64encode(data).decode('ascii')

    response = {}
    for key, item in refs.items():
        ref = reference(item) if isinstance(item, dict) else item
        response[key] = dict(bytes=encode(ref),
            result=key in origins and (isinstance(ref, bytes) or ref.media_type == 'application/json'),
            payloads={r['sha256']: encode(reference(r)) for r in origins.get(key, {}).get('payloads', [])})
    return response
