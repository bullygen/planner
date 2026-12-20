"""Copy one authorized accepted revision to a new, privately owned project."""

import json
import re
import uuid

from sqlalchemy import insert, select, update

from aps_app.projects.code.preparation.generator_inputs import actual
from aps_app.projects.code.storage import read_source
from aps_app.db.schema import branches, jobs, members, project_forks, project_inputs, projects
from aps_app.projects.access import encode, policy, require
from aps_app.projects.events import append_event
from aps_app.scripts.spec import load_bundle
from planner.domain import ArtifactRef
from planner.domain.jobs import artifact_references
from planner.domain.jobs.publications import validate_publications
from planner.errors import PlannerError
from planner.storage.local_project_store import digest
from planner.storage.model_inputs import restore_model_files


class ProjectForks:
    def _copy_access(self, connection, project, actor, revision):
        raw = connection.execute(select(members.c.policy).where(members.c.project_id == project['id'],
            members.c.user_id == actor)).scalar_one_or_none()
        if raw is None and project['public_revision'] != revision:
            raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
        access = json.loads(raw) if raw else policy('reader')
        require(access, 'read', path='')
        if project['public_revision'] != revision:
            require(access, 'fork.project')
        return access

    def _copy_input_origin(self, connection, source, revision, snapshot, name, raw):
        ref = ArtifactRef.from_dict(raw)
        document = json.loads(self.store.read_artifact(source, ref))
        if digest(snapshot.get_item(name).to_dict()) != document['entity_hash']:
            raise PlannerError('PREPARATION_INTEGRITY', 'Снимок подготовки изменён')
        definition_name = document.get('fork_definition')
        if definition_name is None:
            definition_name = connection.execute(select(jobs.c.object_name).where(jobs.c.project_id == source,
                jobs.c.id == document['job_id'], jobs.c.operation == 'run_script')).scalar_one_or_none()
        if not definition_name or not any(item.name == definition_name for item in snapshot.get_items()):
            raise PlannerError('PREPARATION_REQUIRED', 'В снимке отсутствует закреплённая программа подготовки')
        definition = snapshot.get_item(definition_name)
        if definition.data['code_ref'] != document['code_ref']:
            raise PlannerError('PREPARATION_INTEGRITY', 'Не совпала версия генератора')
        bundle = load_bundle(self.store, source, document['code_ref'])
        manifest = document.pop('run_manifest_ref', None)
        if manifest is not None:
            document['origin_manifest_sha256'] = manifest['sha256']
        if not document.get('execution'):
            if not manifest or manifest['size_bytes'] > 4 * 1024**2:
                raise PlannerError('SOURCE_GENERATOR_LIMIT', 'Нужен закреплённый manifest генератора')
            saved = json.loads(self.store.read_artifact(source, ArtifactRef.from_dict(manifest)))
            document['execution'] = actual(definition.data, (saved.get('provenance', {}).get('environment') or {}).get('manifest_digest'))
        document.setdefault('origin_project', source)
        document.setdefault('origin_revision', revision)
        document['fork_definition'] = definition_name
        return document, bundle['files']

    def copy_project(self, source, actor, *, revision, title, request_key):
        if (not isinstance(revision, str) or not revision or not isinstance(title, str) or not 1 <= len(title) <= 256
                or not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('PROJECT_FORK_REQUEST', 'Укажите ревизию, название и ключ запроса форка')
        match = (project_forks.c.source == source, project_forks.c.actor == actor, project_forks.c.request_key == request_key)
        def source_row(connection):
            row = connection.execute(select(projects).where(projects.c.id == source, projects.c.ready == 1)
                                     .with_for_update()).mappings().first()
            if not row:
                raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
            return row
        def receipt(target, accepted):
            return {'project_id': target, 'branch_id': 'main', 'revision': accepted,
                    'source_project': source, 'source_revision': revision}
        # Reserve an ACL-protected namespace before creating any files. Concurrent retries
        # serialize on the source row, and recover the same target and request.
        with self.database.transaction(write=True) as connection:
            project = source_row(connection)
            previous = connection.execute(select(project_forks, projects.c.title).join(projects,
                projects.c.id == project_forks.c.target).where(*match)).mappings().first()
            if previous:
                if previous['source_revision'] != revision or previous['title'] != title:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ относится к другому форку')
                if previous['revision']:
                    return receipt(previous['target'], previous['revision'])
            self._copy_access(connection, project, actor, revision)
            self._revision(connection, source, revision)
            target = previous['target'] if previous else 'aps_' + uuid.uuid4().hex
            if not previous:
                if self.store.project_path(target).exists():
                    raise PlannerError('PROJECT_EXISTS', 'Каталог проекта уже существует')
                connection.execute(insert(projects).values(id=target, title=title, title_folded=title.casefold(), owner=actor, ready=0, event_cursor=0))
                connection.execute(insert(members).values(project_id=target, user_id=actor, policy=json.dumps(policy('owner'))))
                connection.execute(insert(project_forks).values(source=source, actor=actor, request_key=request_key,
                    source_revision=revision, target=target))
        self.store.project_path(target).mkdir(exist_ok=True)
        with self.store.lock(target), self.database.transaction(write=True) as connection:
            project = source_row(connection)
            finished = connection.execute(select(project_forks.c.revision).where(*match)).scalar_one()
            if finished:
                return receipt(target, finished)
            access = self._copy_access(connection, project, actor, revision)
            row = self._revision(connection, source, revision)
            snapshot = self._snapshot(source, row)
            active_workflow = self._active_workflow(connection, row, snapshot.to_dict())
            source_documents = []
            for name in json.loads(row['source_refs']):
                doc = read_source(self, source, row, snapshot, access, name, connection=connection)
                workspace = doc.pop('workspace', {})
                if workspace.get('code_commit'):
                    doc['origin_git_commit'] = workspace['code_commit']
                source_documents.append(doc)
            prepared, bundle_files = {}, []
            for name, raw in json.loads(row['prepared_refs']).items():
                prepared[name], files = self._copy_input_origin(connection, source, revision, snapshot, name, raw)
                bundle_files.append(files)
            snapshot.name = target
            if any(item.name == 'metadata' for item in snapshot.get_items()):
                snapshot.get_item('metadata').title = title
            validate_publications(snapshot)
            model_inputs = self._revision_inputs(source, row)
            references = artifact_references([snapshot.to_dict(), prepared, bundle_files, source_documents])
            self.store.materialize_fork(source, snapshot, [*references, *artifact_references(model_inputs)])
            restore_model_files(self.store, target, model_inputs)
            hashes = sorted({ref.sha256 for ref in references})
            for offset in range(0, len(hashes), 200):
                copied = connection.execute(select(project_inputs).where(project_inputs.c.project_id == source,
                    project_inputs.c.sha256.in_(hashes[offset:offset + 200]))).mappings().all()
                if copied:
                    connection.execute(insert(project_inputs), [dict(item) | {'project_id': target, 'created_by': actor} for item in copied])
            from aps_app.projects.code.physical_sources import fork_file_choices
            visible = set(hashes)
            source_documents = [fork_file_choices(document, visible) for document in source_documents]
            accepted = self._publish(connection, snapshot, actor, source_documents=source_documents, prepared_documents=prepared,
                                     model_inputs=model_inputs or {})
            connection.execute(insert(branches).values(project_id=target, id='main', owner=actor, protected=1, head_revision=accepted))
            append_event(connection, target, 'project.created', 'main', accepted)
            if active_workflow:
                append_event(connection, target, 'graph.changed', 'main', accepted, entity_ref=encode(('items', active_workflow)))
            connection.execute(update(project_forks).where(*match).values(revision=accepted))
            connection.execute(update(projects).where(projects.c.id == target).values(ready=1))
            return receipt(target, accepted)
