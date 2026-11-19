"""Immutable job inputs and a private output store; no server database in the bundle."""

import json
import os
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath

from planner.domain import ArtifactRef, JobEnvelope
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json, digest, file_digest, fsync_directory, safe_path

FORMAT = 'aps-job-input-1.0'


def regular_path(root, relative):
    root = Path(root)
    item = PurePosixPath(relative)
    if ('\\' in relative or '\0' in relative or item.is_absolute() or item.as_posix() != relative
            or any(part in {'', '.', '..'} for part in relative.split('/'))):
        raise PlannerError('JOB_BUNDLE_PATH', 'Нужен безопасный относительный путь')
    path = root
    for part in item.parts:
        path = path / part
        if path.is_symlink():
            raise PlannerError('JOB_BUNDLE_PATH', 'Символьные ссылки в job bundle запрещены')
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise PlannerError('JOB_BUNDLE_MISSING', 'Объявленный файл job bundle отсутствует')
    return path


def read_json(root, relative, *, max_bytes=64 * 1024**2):
    path = regular_path(root, relative)
    if path.stat().st_size > max_bytes:
        raise PlannerError('JOB_BUNDLE_LIMIT', 'JSON превышает разрешённый размер')
    with path.open('rb') as stream:
        content = stream.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise PlannerError('JOB_BUNDLE_LIMIT', 'JSON превышает разрешённый размер')
    return json.loads(content)


def input_references(request):
    refs = artifact_references(request)
    unique = {}
    for reference in refs:
        identity = (reference.sha256, reference.size_bytes)
        if reference.relative_path in unique and unique[reference.relative_path][0] != identity:
            raise PlannerError('JOB_BUNDLE_INVALID', 'Один путь обозначает разные входные байты')
        unique[reference.relative_path] = (identity, reference)
    return [unique[key][1] for key in sorted(unique)]


def verify_reference(root, reference):
    path = regular_path(root, reference.relative_path)
    if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
        raise PlannerError('JOB_INPUT_CHANGED', 'Содержимое закреплённого файла изменилось')
    return path


def verify_bundle(root):
    root = Path(root)
    receipt = read_json(root, 'bundle.json')
    request = read_json(root, 'request.json')
    if (receipt.get('format_id') != FORMAT or digest(request) != receipt.get('request_sha256')
            or type(receipt.get('fencing_token')) is not int or receipt['fencing_token'] < 1):
        raise PlannerError('JOB_BUNDLE_INVALID', 'Не совпала идентичность job bundle')
    envelope = JobEnvelope.from_dict(request)
    if (envelope.to_dict() != request or envelope.job_id != receipt.get('job_id')
            or envelope.project_id != receipt.get('project_id')):
        raise PlannerError('JOB_BUNDLE_INVALID', 'Некорректный JobEnvelope')
    refs = input_references(request)
    if [ref.to_dict() for ref in refs] != receipt.get('artifacts'):
        raise PlannerError('JOB_BUNDLE_INVALID', 'Не совпал список входных артефактов')
    for reference in refs:
        verify_reference(root / 'artifacts', reference)
    snapshot = read_json(root / 'artifacts', envelope.input_project.relative_path)
    declared = {(ref.relative_path, ref.sha256, ref.size_bytes) for ref in refs}
    if any((ref.relative_path, ref.sha256, ref.size_bytes) not in declared for ref in artifact_references(snapshot)):
        raise PlannerError('JOB_BUNDLE_INVALID', 'Снимок ссылается на необъявленный артефакт')
    return request, receipt, snapshot


def prepare_bundle(store, jobs, job, destination):
    """Coordinator-only staging from authorized, hash-checked project references."""
    jobs.queue.check_claim(job['id'], job['token'], generation=job['fencing_token'])
    request = jobs.read_request(job)
    if request.get('format_id') != 'job-request-1.0':
        raise PlannerError('JOB_BUNDLE_UNSUPPORTED', 'Для изолированного запуска нужен JobEnvelope')
    destination = Path(destination).absolute()
    if destination.exists():
        raise PlannerError('JOB_BUNDLE_EXISTS', 'Рабочий вход попытки уже существует')
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.job-input-', dir=destination.parent))
    try:
        references = input_references(request)
        for reference in references:
            source = store.artifact_path(job['project_id'], reference)
            target = safe_path(temporary / 'artifacts', reference.relative_path)
            # Source and destination containment are checked independently of ArtifactRef.
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as incoming, target.open('xb') as outgoing:
                shutil.copyfileobj(incoming, outgoing, length=1024**2)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            verify_reference(temporary / 'artifacts', reference)
        atomic_json(temporary / 'request.json', request)
        atomic_json(temporary / 'bundle.json', {'format_id': FORMAT, 'job_id': job['id'],
            'project_id': job['project_id'], 'fencing_token': job['fencing_token'],
            'request_sha256': digest(request), 'artifacts': [ref.to_dict() for ref in references]})
        verify_bundle(temporary)
        jobs.queue.check_claim(job['id'], job['token'], generation=job['fencing_token'])
        # Read-only mounts provide the actual container boundary. These modes also
        # prevent accidental edits in a trusted local protocol test.
        for path in temporary.rglob('*'):
            if path.is_file():
                path.chmod(0o444)
        temporary.rename(destination)
        fsync_directory(destination.parent)
        return destination
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def materialize_inputs(workspace, input_root, request, project):
    """Private CAS copies preserve the existing ProjectStore API for file-based providers.

    Only declared content-addressed inputs are copied. No host files, system data,
    or source project directories are exposed. The original input bundle remains
    read-only; the copies consume job disk capacity and are verified on collection.
    """
    store = ProjectStore(workspace)
    store.create(project.name)
    for reference in input_references(request):
        if reference.relative_path != f'objects/sha256/{reference.sha256[:2]}/{reference.sha256}':
            raise PlannerError('JOB_INPUT_NONPORTABLE', 'Вход задания должен быть content-addressed ArtifactRef')
        source = verify_reference(Path(input_root) / 'artifacts', reference)
        store.put_artifact_file(project.name, source, role=reference.role,
            media_type=reference.media_type, expected_reference=reference)
    store.save(project.name, project)
    return store
