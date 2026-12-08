"""Private source-merge receipts on the existing workspace/publication boundary."""

import json
import time

from sqlalchemy import select, update

from aps_app.code.storage import read_source
from aps_app.db.schema import workspace_requests, workspaces
from aps_app.workspaces.git import file_path, text_file
from aps_app.workspaces.source_merge import compare, identity, projection_hash, summary
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.domain.content import json_bytes


class SourceMerges:
    def _accepted_source(self, connection, project, actor, revision, name):
        access = self._access(connection, project, actor)
        row = self.projects._revision(connection, project, revision)
        snapshot = self.projects._snapshot(project, row)
        return read_source(self.projects, project, row, snapshot, access, name)

    def _merge_document(self, connection, project, actor, workspace, request_id):
        self._access(connection, project, actor, workspace)
        record = connection.execute(select(workspace_requests).where(workspace_requests.c.id == request_id,
            workspace_requests.c.workspace_id == workspace, workspace_requests.c.user_id == actor)).mappings().first()
        if record is None:
            raise PlannerError('DRAFT_NOT_FOUND', 'Сравнение исходников не найдено')
        payload = json.loads(record['payload'])
        if payload['client'].get('kind') != 'source_merge_preview':
            raise PlannerError('DRAFT_NOT_FOUND', 'Нужен запрос сравнения исходников')
        reference = ArtifactRef.from_dict(payload['prepared']['merge_ref'])
        return json.loads(self.projects.store.read_artifact(project, reference))

    def merge_preview(self, project, actor, workspace, *, version, target_revision, target_graph, request_key):
        if any(not isinstance(value, str) or not value for value in (target_revision, target_graph)):
            raise PlannerError('INPUT_INVALID', 'Нужны ревизия и имя принятого графа')
        payload = {'kind': 'source_merge_preview', 'version': version, 'target_revision': target_revision, 'target_graph': target_graph}
        def prepare(row):
            self.version(row, version)
            if not row['graph_name']:
                raise PlannerError('SOURCE_MERGE_BASE', 'У рабочей области ещё нет принятого исходного графа')
            with self.database.transaction() as connection:
                if self.projects._branch(connection, project, row['branch_id'])['head_revision'] != target_revision:
                    raise PlannerError('REVISION_CONFLICT', 'Выберите текущую принятую ревизию ветви')
                base = self._accepted_source(connection, project, actor, row['applied_revision'], row['graph_name'])
                incoming = self._accepted_source(connection, project, actor, target_revision, target_graph)
                ancestor, seen = incoming, set()
                for _ in range(64):
                    if identity(ancestor) == identity(base):
                        break
                    parent = ancestor.get('source_parent')
                    if not parent or (parent['revision'], parent['object_name']) in seen:
                        raise PlannerError('SOURCE_MERGE_UNRELATED', 'Граф не имеет подтверждённой общей базы с рабочей областью')
                    seen.add((parent['revision'], parent['object_name']))
                    ancestor = self._accepted_source(connection, project, actor, parent['revision'], parent['object_name'])
                    if identity(ancestor) != parent['identity']:
                        raise PlannerError('SOURCE_INTEGRITY', 'Нарушена связь исходников между ревизиями')
                else:
                    raise PlannerError('SOURCE_MERGE_LIMIT', 'Цепочка исходников превышает 64 ревизии')
                from aps_app.code.physical_sources import attach
                def expanded(source, revision):
                    if source.get('format_id') != 'aps-project-source-2.0' or source['manifest'].get('physical_worlds'):
                        return source
                    snapshot = self.projects._snapshot(project, self.projects._revision(connection,project,revision))
                    return attach(source,lambda name:snapshot.get_item(name).to_dict())
                if projection_hash(base) != row['applied_source_hash']:
                    base = expanded(base,row['applied_revision'])
                if projection_hash(base) != row['applied_source_hash']:
                    raise PlannerError('SOURCE_MERGE_BASE','Сохранённая база исходника больше не соответствует рабочей области')
                if base.get('manifest',{}).get('physical_worlds'):
                    incoming = expanded(incoming,target_revision)
            document = {'version': version, 'code_commit': row['head_commit'], 'base_revision': row['applied_revision'],
                'base_graph': row['graph_name'], 'target_revision': target_revision, 'target_graph': target_graph,
                'target_hash': projection_hash(incoming), 'files': compare(self.repository(project, workspace), row['head_commit'], base, incoming)}
            reference = self.projects.store.put_artifact(project, json_bytes(document), role='workspace-source-merge')
            return {'merge_ref': reference.to_dict(), 'summary': summary(document)}
        return self._preview(project, actor, workspace, request_key, payload, prepare)

    def merge_file(self, project, actor, workspace, request_id, path):
        with self.database.transaction() as connection:
            document = self._merge_document(connection, project, actor, workspace, request_id)
            row = document['files'].get(file_path(path))
            if row is None:
                raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Файл не входит в сравнение')
            return {'path': path, **row}

    def merge_apply(self, project, actor, workspace, merge_request, *, version, resolutions, request_key):
        if not isinstance(resolutions, dict):
            raise PlannerError('INPUT_INVALID', 'Нужен словарь разрешённых конфликтов')
        payload = {'kind': 'source_merge_apply', 'merge_request': merge_request, 'version': version, 'resolutions': resolutions}
        record, _ = self._request(project, actor, workspace, request_key, payload)
        if record['response']:
            return json.loads(record['response'])
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            row = self._access(connection, project, actor, workspace, capability='edit', lock=True)
            if (saved := self._saved_response(connection, record)) is not None:
                return saved
            try:
                self.version(row, version)
                document = self._merge_document(connection, project, actor, workspace, merge_request)
                if document['version'] != version or document['code_commit'] != row['head_commit']:
                    raise PlannerError('WORKSPACE_CONFLICT', 'После сравнения изменились личные файлы; повторите сравнение')
                if self.projects._branch(connection, project, row['branch_id'])['head_revision'] != document['target_revision']:
                    raise PlannerError('REVISION_CONFLICT', 'После сравнения изменилась ветвь; повторите сравнение')
                conflicts = {path for path, item in document['files'].items() if item['conflict']}
                if set(resolutions) != conflicts:
                    raise PlannerError('SOURCE_MERGE_UNRESOLVED', 'Явно разрешите каждый конфликт и только конфликтные файлы')
                changes = {path: resolutions[path] if path in resolutions else item['merged'] for path, item in document['files'].items()}
                for value in changes.values():
                    if value is not None:
                        text_file(value)
                commit = self.repository(project, workspace).prepare_files(changes, base=row['head_commit'], actor=actor, request_id=record['id'])
            except PlannerError as error:
                return self._finish(connection, record, {'status': 'conflict' if error.code in {'1645_WORKSPACE_CONFLICT', '1061_REVISION_CONFLICT'} else 'invalid',
                    'code': error.code, 'request_id': record['id']})
            updates = {'head_commit': commit, 'version': version + 1, 'updated_at': time.time(),
                'base_revision': document['target_revision'], 'applied_revision': document['target_revision'],
                'graph_name': document['target_graph'], 'applied_source_hash': document['target_hash']}
            # A merged draft may be invalid Python. It is retained, never executed
            # or published to the project as an accepted graph by this operation.
            requires_apply, validation_code = True, None
            try:
                parsed = self.projection(row | updates)
                requires_apply = projection_hash(parsed.document()) != document['target_hash']
            except PlannerError as error:
                validation_code = error.code
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(**updates))
            return self._finish(connection, record, {'status': 'merged', 'version': version + 1, 'code_commit': commit,
                'target_revision': document['target_revision'], 'graph_name': document['target_graph'],
                'requires_apply': requires_apply, 'validation_code': validation_code, 'request_id': record['id']})
