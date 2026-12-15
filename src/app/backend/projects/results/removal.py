"""Remove a completed publication without mutating revisions, other runs or their inputs."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select

from aps_app.db.schema import jobs, project_inputs, revisions, submissions, workspaces
from aps_app.projects.access import require
from planner.domain import MissionProject, RunManifest
from planner.domain.jobs import artifact_references
from planner.domain.jobs.publications import KEY, merge_publication_index, validate_publications
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, project_tmp, safe_path


def _check_links(service, connection, project, job):
    from aps_app.workspaces.service import Workspaces

    editors = Workspaces(service)
    query = select(workspaces.c.id, workspaces.c.head_commit).where(workspaces.c.project_id == project)
    for row in connection.execute(query):
        repository = editors.repository(project, row.id)
        files = repository.files(row.head_commit)
        for path in ('.aps-editor/inputs.json', 'script.json'):
            if path in files and job in repository.content(row.head_commit, path):
                raise PlannerError('REVISION_CONFLICT',
                    'Результат выбран для скрипта. Отвяжите его в разделе «Данные» IDE и сохраните файлы.')


def _protected(service, connection, project, job, root):
    """Check historical inputs too. A branch can resume any accepted revision."""
    protected = set(connection.execute(select(project_inputs.c.sha256).where(
        project_inputs.c.project_id == project)).scalars())
    seen = set()
    for row in connection.execute(select(revisions).where(revisions.c.project_id == project)).mappings():
        refs = [json.loads(row[key]) for key in ('snapshot_ref', 'prepared_refs', 'source_refs',
                'journal_ref', 'model_inputs_ref') if row[key]]
        for ref in artifact_references(refs):
            protected.add(ref.sha256)
            if ref.sha256 in seen:
                continue
            seen.add(ref.sha256)
            raw = service.store.read_artifact(project, ref)
            if job.encode() in raw:
                raise PlannerError('REVISION_CONFLICT',
                    'На этот расчёт ссылается сохранённая версия проекта. Удаление нарушит повторный расчёт.')
            protected.update(item.sha256 for item in artifact_references(json.loads(raw)))
    for path in safe_path(root, 'runs').glob('*/request.json'):
        raw = safe_path(root, path.relative_to(root).as_posix()).read_bytes()
        if path.parent.name != job and job.encode() in raw:
            raise PlannerError('REVISION_CONFLICT', 'Результат выбран как вход другого задания.')
        protected.update(item.sha256 for item in artifact_references(json.loads(raw)))
    return protected


def _remaining(current, job, revision):
    """Rebuild the publication index with only verified surviving entries."""
    index = validate_publications(current)
    manifest = current.get_item(job['id'])
    if (not isinstance(manifest, RunManifest) or manifest.state != 'COMPLETE' or manifest.name not in index
            or manifest.provenance.get('experiment_revision', {}).get('revision') != revision
            or manifest.provenance.get('result_name') != job['result_name']):
        raise PlannerError('JOB_PUBLICATION_CONFLICT', 'Публикация не совпадает с заданием')
    outputs = {row['name']: row['fingerprint'] for row in manifest.provenance['outputs']}
    items = current.get_all()
    if any(name not in items or items[name].fingerprint() != value for name, value in outputs.items()):
        raise PlannerError('JOB_PUBLICATION_CONFLICT', 'Состав публикации изменился')
    # Identical computations may return the same content-addressed object.
    candidates = set(outputs)
    for item in items.values():
        if isinstance(item, RunManifest) and item.name != manifest.name:
            candidates.difference_update(row['name'] for row in item.provenance.get('outputs', ()))
    doc = current.to_dict()
    retained = doc['items']
    retained.pop(manifest.name)
    retained['metadata']['provenance'].pop(KEY, None)
    # Keep any dependencies of other surviving output objects, including nested L1 schedules.
    pending = [row for name, row in retained.items() if name not in candidates]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str) and value in candidates:
            candidates.remove(value)
            pending.append(retained[value])
        elif value == job['id']:
            raise PlannerError('REVISION_CONFLICT', 'На это задание ссылается другой результат.')
    removed = [retained.pop(name) for name in candidates]
    remaining = MissionProject.from_dict(doc)
    expected = {key: value for key, value in index.items() if key in retained}
    merge_publication_index(remaining, expected)
    body = remaining.to_dict()
    validate_publications(body, expected=expected)
    artifacts = {ref.sha256: ref for ref in artifact_references([manifest.to_dict(), *removed])}
    for ref in artifact_references(body):
        artifacts.pop(ref.sha256, None)
    return body, artifacts


def delete_result(service, project, job_id, actor, revision):
    """Authorise the exact receipt and roll filesystem changes back on SQL failure."""
    with service.database.transaction() as connection:
        service._access(connection, project, actor)
    with service.store.lock(project) as root, TemporaryDirectory(dir=project_tmp(root)) as staging, ExitStack() as rollback:
        stage = Path(staging)
        with service.database.transaction(write=True) as connection:
            _, policy = service._access(connection, project, actor, lock=True)
            require(policy, 'read', path='')
            require(policy, 'run')
            receipt = connection.execute(select(submissions).where(
                submissions.c.project_id == project, submissions.c.job_id == job_id)).mappings().first()
            if receipt is None:
                raise PlannerError('JOB_NOT_FOUND', 'Задание не найдено')
            job = service.jobs.queue.get(job_id, connection=connection)
            if receipt['user_id'] != actor or job['owner'] != actor or job['project_id'] != project:
                raise PlannerError('PROJECT_FORBIDDEN', 'Удалить результат может только автор расчёта')
            if revision != receipt['revision']:
                raise PlannerError('REVISION_CONFLICT', 'Выберите результат заново. Версия проекта не совпадает.')
            if job['status'] == 'DELETED':
                return {'job_id': job_id, 'deleted': True}
            if job['status'] != 'COMPLETE':
                raise PlannerError('JOB_NOT_COMPLETE', 'Удалять можно только готовые результаты')
            # A running worker can have written new shared data before publishing its manifest.
            if connection.execute(select(jobs.c.id).where(jobs.c.project_id == project,
                    jobs.c.status.in_(['RUNNING', 'PAUSED', 'UNKNOWN_EXTERNAL_OUTCOME'])).limit(1)).first():
                raise PlannerError('REVISION_CONFLICT', 'Сначала завершите активные расчёты проекта.')
            _check_links(service, connection, project, job_id)
            protected = _protected(service, connection, project, job_id, root)
            body, artifacts = _remaining(service.store.open(project), job, revision)
            service.jobs.queue.delete_result(connection, job_id)
            original = safe_path(root, 'project.json')
            backup = stage / 'previous.json'
            os.link(original, backup)
            rollback.callback(os.replace, backup, original)
            atomic_json(original, body)
            run = safe_path(root, 'runs/' + job_id)
            run.rename(stage / 'run')
            rollback.callback(os.replace, stage / 'run', run)
            for sha, ref in artifacts.items():
                if sha in protected:
                    continue
                path = service.store.artifact_path(project, ref)
                if path != root / 'objects' / 'sha256' / sha[:2] / sha:
                    raise PlannerError('ARTIFACT_CORRUPTED', 'Проверьте путь к файлу результата')
                path.rename(stage / sha)
                rollback.callback(os.replace, stage / sha, path)
        rollback.pop_all()
    return {'job_id': job_id, 'deleted': True}
