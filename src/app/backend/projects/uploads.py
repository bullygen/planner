"""Bounded, resumable-by-content project input publication for scientific files."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from sqlalchemy import insert, select

from aps_app.projects.access import require
from aps_app.db.schema import project_inputs
from planner.errors import PlannerError
from planner.storage.local_project_store import artifact_reference, fsync_directory, safe_path


def input_catalogue(service, project, actor, *, after, limit):
    service._page(limit, 0)
    with service.database.transaction() as connection:
        _, access = service._access(connection, project, actor)
        require(access, 'read', path='')
        rows = connection.execute(select(project_inputs.c.sha256, project_inputs.c.filename, project_inputs.c.reference).where(
            project_inputs.c.project_id == project, project_inputs.c.sha256 > after).order_by(project_inputs.c.sha256).limit(limit + 1)).mappings().all()
        return {'inputs': [{'filename': row['filename'], 'reference': json.loads(row['reference'])} for row in rows[:limit]],
                'next_after': rows[limit - 1]['sha256'] if len(rows) > limit else None,
                'can_upload': 'edit' in access['capabilities'] and '' in access['write_paths']}


def registered_files(connection, project):
    """List project names for the world editor after its full-project read check."""
    choices = {}
    rows = connection.execute(select(project_inputs.c.filename, project_inputs.c.reference).where(
        project_inputs.c.project_id == project).order_by(project_inputs.c.filename, project_inputs.c.sha256))
    for name, reference in rows:
        ref = json.loads(reference)
        choices[name] = ref if name not in choices or choices[name] == ref else None
    return choices


class InputUpload:
    def __init__(self, service, project, actor, sha256, size_bytes, media_type, filename):
        if (sha256 is not None and not re.fullmatch('[a-f0-9]{64}', sha256) or type(size_bytes) is not int or size_bytes < 0
                or not re.fullmatch(r'[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,128}', media_type)):
            raise PlannerError('INPUT_INVALID', 'Нужны SHA-256, размер и MIME-тип файла')
        if (not isinstance(filename, str) or len(filename) > 255 or not filename.isprintable()
                or '\\' in filename or any(part in ('', '.', '..') or re.match(r'^[a-zA-Z]:', part)
                                           for part in filename.split('/'))):
            raise PlannerError('INPUT_INVALID', 'Укажите относительное имя файла в проекте')
        self.service, self.project, self.actor = service, project, actor
        self.expected, self.size, self.media_type, self.filename = sha256, size_bytes, media_type, filename
        self.hash, self.received = hashlib.sha256(), 0
        self.stream = self.path = None

    def _authorize(self, connection, *, lock=False):
        _, access = self.service._access(connection, self.project, self.actor, lock=lock)
        require(access, 'edit', path='')

    def begin(self):
        store = self.service.store
        with self.service.database.transaction() as connection:
            self._authorize(connection)
        with store.lock(self.project) as root:
            stage = safe_path(root, 'tmp')
            for previous in stage.glob('.input-upload-*'):
                if previous.is_symlink() or not previous.is_file():
                    continue
                with previous.open('rb') as orphan:
                    try:
                        fcntl.flock(orphan, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        continue
                    previous.unlink(missing_ok=True)
            if self.expected is not None:
                ref = artifact_reference(self.expected, self.size, role='project-input', media_type=self.media_type)
                if safe_path(root, ref.relative_path).exists():
                    store.artifact_path(self.project, ref)
                    return
            store.check_quota(root, self.size)
            self.stream = tempfile.NamedTemporaryFile(dir=stage, prefix='.input-upload-', delete=False)
            self.path = self.stream.name
            fcntl.flock(self.stream, fcntl.LOCK_EX)
            # All concurrent writers see the entire logical reservation in check_quota.
            self.stream.truncate(self.size)

    def write(self, block):
        self.received += len(block)
        if self.received > self.size:
            raise PlannerError('REQUEST_TOO_LARGE', 'Поток превышает объявленный размер')
        self.hash.update(block)
        if self.stream:
            self.stream.write(block)

    def finish(self):
        checksum = self.hash.hexdigest()
        if self.received != self.size or self.expected is not None and checksum != self.expected:
            raise PlannerError('ARTIFACT_CHANGED', 'Полученные байты не совпадают с объявленными размером и SHA-256')
        if self.stream:
            self.stream.flush()
            os.fsync(self.stream.fileno())
        store = self.service.store
        ref = artifact_reference(checksum, self.size, role='project-input', media_type=self.media_type)
        with store.lock(self.project) as root, self.service.database.transaction(write=True) as connection:
            self._authorize(connection, lock=True)
            registered = connection.execute(select(project_inputs.c.filename, project_inputs.c.reference).where(
                project_inputs.c.project_id == self.project, project_inputs.c.sha256 == checksum)).mappings().one_or_none()
            if registered is None:
                collision = connection.execute(select(project_inputs.c.sha256).where(
                    project_inputs.c.project_id == self.project, project_inputs.c.filename == self.filename).limit(1)).first()
                if collision is not None:
                    raise PlannerError('INPUT_INVALID', 'Это имя уже занято. Укажите другой путь в проекте')
            destination = safe_path(root, ref.relative_path)
            if destination.exists():
                store.artifact_path(self.project, ref)
            elif self.path is not None:
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(self.path, destination)
                self.path = None
                fsync_directory(destination.parent)
            else:
                raise PlannerError('ARTIFACT_CHANGED', 'Ранее принятый артефакт недоступен')
            if registered is None:
                connection.execute(insert(project_inputs).values(project_id=self.project, sha256=checksum, filename=self.filename,
                    reference=json.dumps(ref.to_dict()), created_by=self.actor))
            else:
                self.filename = registered['filename']
                return json.loads(registered['reference'])
        return ref.to_dict()

    def close(self):
        if self.path:
            with self.service.store.lock(self.project):
                try:
                    os.unlink(self.path)
                except FileNotFoundError:
                    pass
        if self.stream:
            self.stream.close()
