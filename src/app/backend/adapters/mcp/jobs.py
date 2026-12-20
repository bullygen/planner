"""Published results, queue commands and links. Trials only execute accepted RunScript jobs."""

import os
from statistics import fmean
from urllib.parse import urlencode

from aps_app.jobs import CONTAINER_EXECUTORS
from aps_app.jobs.compute_budget import resolve_limits

from planner.domain.content import digest, json_bytes
from planner.errors import PlannerError

from .references import invalid, ref, resolve, text_page


def monitor(c, result, calendar, **window):
    if calendar:
        if result or calendar == 'outputs' and any(v is not None for v in window.values()):
            invalid('calendar')
        return c.projects.read_job(*c.target, calendar=calendar, offset=c.offset, limit=min(c.limit, 100), **window)
    if any(v is not None for v in window.values()):
        invalid('calendar', 'window')
    data = c.projects.read_job(*c.target, result=result)
    if result:
        return dict(job_id=c.key, revision=data['revision'], sha256=digest(data),
                    **text_page(json_bytes(data).decode(), c.offset, c.limit))
    return data


def cancel(c):
    if 'expected_version' not in c.bound:
        invalid('ref', 'versioned job ref from monitor')
    try:
        job = c.projects.control_job(*c.target, action='cancel', expected_version=c.bound['expected_version'], request_key=c.request_id)
    except PlannerError as exc:
        current = c.projects.read_job(*c.target)
        if exc.symbol not in ('JOB_VERSION_CONFLICT', 'JOB_TRANSITION_INVALID') or current['status'] not in (
                'COMPLETE', 'FAILED', 'CANCELLED', 'UNKNOWN_EXTERNAL_OUTCOME'):
            raise
        job = current
    return job | {'stopped': job['status'] == 'CANCELLED', 'accepted': job['requested'] == 'cancel' or job['status'] == 'CANCELLED'}


def trial(c, version, script_request, budget, environment):
    executor = os.environ.get('APS_SCRIPT_EXECUTOR', 'podman')
    if not (executor == 'sandbox' or executor in CONTAINER_EXECUTORS and environment):
        raise PlannerError('ISOLATED_EXECUTOR_REQUIRED', 'Выберите утверждённое окружение с изоляцией скриптов')
    maxima = {'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'wall_time_s': 30., 'cpu_time_s': 30., 'simulator_calls': 1}
    policy = resolve_limits(data_root=c.projects.store.root)
    limits = {k: min(v, policy[k]) for k, v in maxima.items()}
    if budget:
        if any(k not in limits or type(v) not in (int, float) or not 0 < v <= limits[k] for k, v in budget.items()):
            raise PlannerError('COMPUTE_BUDGET_INVALID', 'Проба ограничена одним ядром, 512 МиБ и 30 секундами')
        limits.update(budget)
    queued = c.ws.submit_script(*c.target, version=version, script_request=script_request, budget=limits,
        environment=environment, request_key=c.request_id, attribution=c.attribution)
    return queued | {'trial': True, 'budget': limits}


def schedule_view(c, view, field, section, time_s, **options):
    if view == 'baselines' and not options['dataset']:
        raise PlannerError('CALENDAR_VLBI_DATASET', 'Укажите набор данных для баз РСДБ')
    return c.projects.read_job(*c.target, calendar=view, plot_field=field, solver_section=section, cursor_s=time_s, **options)


def schedule(c, branch, changes, content, movable, **fields):
    if (changes is None) == (not content) or content and movable is not None:
        raise PlannerError('CALENDAR_EDITS_REQUIRED', 'Передайте список правок или файл расписания')
    return c.projects.calendar_version(c.pid, branch, c.user, job=c.key, changes=changes, movable=movable,
        content=content or None, request_key=c.request_id, source_guard=c.guard, **fields)


def related(c, value):
    pid, kind, key, _ = resolve(value)
    if pid != c.pid or kind != 'job':
        invalid('other_ref', 'job in this project')
    return key


def compare(c, other_ref):
    def result(job):
        value = c.projects.read_job(c.pid, job, c.user, result=True)
        return dict(job_id=job, revision=value['revision'], result_digest=digest(value['result']))
    left, right = result(c.key), result(related(c, other_ref))
    return dict(left=left, right=right, same_revision=left['revision'] == right['revision'],
                same_result=left['result_digest'] == right['result_digest'], scientific_comparison='NOT_PERFORMED')


def value(c, path, step):
    recorded = c.projects.read_job(*c.target, field=path, step=step, describe=path is None)
    recorded['run_ref'] = ref(c.pid, 'job', c.key)
    return recorded


def metric(c, path, step, unit, other_refs, group_by):
    if not 1 <= len(other_refs) <= 49 or not step or not unit:
        invalid('other_refs', '1..49 jobs, explicit step, path and unit')
    origin = None
    groups = {}
    rows = []
    for job in [c.key, *(related(c, item) for item in other_refs)]:
        row = c.projects.read_job(c.pid, job, c.user, field=path, step=step)
        if not row['unit']:
            raise PlannerError('UNIT_MISSING', 'В опубликованном результате нет единицы для этого поля', path=path)
        if row['unit'] != unit:
            raise PlannerError('UNIT_INCOMPATIBLE', 'Единицы показателей различаются', expected=unit, actual=row['unit'])
        signature = {k: row[k] for k in ('type', 'format_id', 'time_scale', 'step', 'path')}
        if rows and signature != origin:
            raise PlannerError('METRIC_SOURCE_INCOMPATIBLE', 'Сверьте тип результата и шкалу времени')
        origin = signature
        number = row['value']
        if number is not None and type(number) not in (int, float):
            raise PlannerError('METRIC_VALUE_INVALID', 'Выберите числовое поле', path=path)
        rows.append(row | dict(job_id=job, run_ref=ref(c.pid, 'job', job)))
        key = job if group_by == 'run' else row['revision'] if group_by else 'all'
        group = groups.setdefault(key, [])
        if number is not None:
            group.append(number)
    return dict(values=rows, unit=unit, origin=origin, missing=sum(r['missing'] for r in rows),
                statistics={key: dict(count=len(nums), mean=fmean(nums), min=min(nums), max=max(nums)) if nums else {'count': 0}
                            for key, nums in groups.items()})


def display(c, view, *, branch_id=None, revision=None, path=None, commit=None, document_id=None,
            step=None, variant=None, node=None, ui_session_id=None):
    kinds = {'workspace': {'ide'}, 'file': {'ide'}, 'document': {'document'}, 'branch': {'graph', 'queue'},
           'project': {'graph', 'queue', 'document'}, 'job': {'queue', 'table', 'gantt', 'analysis'}}
    if view not in kinds.get(c.kind, ()) or (c.kind == 'file' and path and path != c.bound['path']):
        invalid('view', 'compatible object and view')
    if (node and view != 'graph' or (step or variant) and view != 'gantt' or document_id and view != 'document'
            or (path or commit) and view not in ('ide', 'document')):
        invalid('args', 'parameters for selected view')
    params = dict(project_id=c.pid, view=view)
    if view in ('table', 'gantt') or c.kind == 'job':
        status = c.projects.read_job(*c.target)
        if view in ('table', 'gantt', 'analysis') and status['status'] != 'COMPLETE':
            raise PlannerError('JOB_NOT_COMPLETE', 'Проверьте фазу через monitor')
        if view == 'gantt':
            c.projects.read_job(*c.target, calendar='window', step=step, variant=variant, limit=1)
        if branch_id and branch_id != status['branch_id'] or revision and revision != status['revision']:
            invalid('revision')
        branch_id, revision = status['branch_id'], status['revision']
        params['run_id'] = c.key
        if view == 'gantt':
            params.update(step=step, variant=variant)
        if view == 'analysis':
            workspace = c.ws.existing_id(c.pid, branch_id, c.user)
            if not workspace:
                raise PlannerError('WORKSPACE_NOT_FOUND', 'Откройте личную IDE')
            c.ws.job(c.pid, c.user, workspace, c.key)
            params['workspace_id'] = workspace
    elif view == 'ide':
        data = c.ws.read(*c.target)
        if branch_id and branch_id != data['branch_id'] or revision and revision != data['base_revision']:
            invalid('revision')
        branch_id = data['branch_id']
        path = c.bound.get('path', path)
        if path:
            c.ws.read_file(*c.target, path, revision=commit)
        elif commit:
            c.ws.git_revision(*c.target, commit)
        params.update(workspace_id=c.key, path=path, commit=commit or data['head_commit'])
        revision = data['base_revision']
    elif view == 'document':
        if c.kind == 'document':
            if c.bound['source'] == 'reference':
                document_id = c.bound['identifier']
            else:
                path, commit = c.bound['identifier'], c.bound['revision']
        if document_id:
            c.state.reference_book.read(document_id, snapshot=c.bound.get('revision'))
            params['document_id'] = document_id
        elif path:
            doc = c.state.documentation.read(c.pid, c.user, path, revision=commit)
            params.update(path=path, commit=doc.get('commit', commit))
        else:
            invalid('document_id')
    if c.kind == 'branch':
        if branch_id and branch_id != c.key:
            invalid('branch_id')
        branch_id = c.key
    state = c.projects.read(c.pid, branch_id or 'main', c.user, revision=revision)
    if view == 'graph' and node:
        graph = state['project']['items'].get(state['active_workflow'], {})
        if node not in graph.get('steps', {}):
            raise PlannerError('SOURCE_NODE_NOT_FOUND', 'Выберите узел открытого графа')
        params['node'] = node
    params.update(branch_id=state['branch_id'], revision=state['revision'])
    url = c.base + '/workbench/#' + urlencode({k: v for k, v in params.items() if v is not None})
    return dict(url=url, switched=False)
