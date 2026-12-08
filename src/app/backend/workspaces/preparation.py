"""Adopt verified RunScript outputs through the existing MSB configure operation."""

import json
import re
import time

from sqlalchemy import select, update

from aps_app.code.managed import generate, source_hash
from aps_app.code.prepared import MAX_BYTES, document as prepared_document
from aps_app.db.schema import branches, workspace_requests, workspaces
from aps_app.projects.access import changed_paths, encode, require
from aps_app.scripts.spec import RESULT, load_bundle
from aps_app.workspaces.generator_controls import GeneratorControls
from planner import MissionPlanner
from planner.domain import ArtifactRef
from planner.domain.jobs import artifact_references
from planner.domain.publications import validate_publications
from planner.errors import PlannerError
from planner.operations.workflow import Configure
from planner.storage.local_project_store import digest, json_bytes


class PreparedInputs(GeneratorControls):
    def _parameter_source(self, project, actor, row, base_revision, object_name):
        from aps_app.code.project_source import manifest, source_paths
        origin = self.projects.read_preparation(project, row['branch_id'], actor, object_name=object_name, revision=base_revision)
        if origin['status'] != 'prepared_snapshot' or not origin.get('parameters'):
            raise PlannerError('SOURCE_PARAMETER_UNDECLARED', 'У этого снимка нет объявленных параметров кода')
        repository = self.repository(row['project_id'], row['id'])
        declaration = manifest(repository.content(row['head_commit'], 'aps-project.json'))
        declared = {key: {field: value for field, value in spec.items() if field in {'symbol', 'title', 'unit', 'targets', 'overrides'}}
                    for key, spec in origin['parameters'].items()}
        from aps_app.code.generators import parameter_ids
        ids = parameter_ids(declaration, origin.get('generator_id'))
        if {key: declaration.get('parameters', {})[key] for key in ids} != declared:
            raise PlannerError('SOURCE_PARAMETER_CONTRACT_CHANGED', 'Изменён контракт параметров; сначала подготовьте новый снимок')
        files = {path: repository.content(row['head_commit'], path) for path in source_paths(declaration)}
        return origin, declaration, files

    def parameter_state(self, project, actor, workspace, *, base_revision, object_name, collection_id=None, row_id=None):
        from aps_app.code.parameters import parse, public
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            if self.projects._branch(connection, project, row['branch_id'])['head_revision'] != base_revision:
                raise PlannerError('REVISION_CONFLICT', 'Принятая ревизия изменилась')
        origin, declaration, files = self._parameter_source(project, actor, row, base_revision, object_name)
        _, parsed = parse(declaration, files)
        result = {'version': row['version'], 'code_commit': row['head_commit'], 'bindings': origin['bindings'],
                'parameters': public({key: parsed[key] for key in origin['parameters']}),
                'snapshot_parameters': origin['parameters']}
        if collection_id is not None or row_id is not None:
            from aps_app.code.collection_overrides import load_bases, row_state
            if collection_id not in result['parameters']:
                raise PlannerError('SOURCE_COLLECTION_INVALID', 'Коллекция не принадлежит этому генератору')
            spec = result['parameters'][collection_id].get('overrides', {})
            if origin['bindings'].get(spec.get('binding')) != object_name:
                raise PlannerError('SOURCE_COLLECTION_TARGET', 'Коллекция не принадлежит выбранному объекту')
            result['collection'] = row_state(result['parameters'], load_bases(self.projects.store, project, origin), collection_id, row_id)
        return result

    def patch_parameters(self, project, actor, workspace, *, version, base_revision, object_name, values, request_key, auto_names=False):
        from aps_app.code.parameters import parse, patch, resolve_target
        if type(auto_names) is not bool or not isinstance(values, dict) or not values or not isinstance(object_name, str) or not isinstance(base_revision, str):
            raise PlannerError('INPUT_INVALID', 'Нужны объект, ревизия и значения объявленных параметров')
        payload = {'kind': 'source_parameters', 'version': version, 'base_revision': base_revision, 'object_name': object_name, 'values': values, **({'auto_names': True} if auto_names else {})}
        record, _ = self._request(project, actor, workspace, request_key, payload)
        if record['response']:
            return json.loads(record['response'])
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            row = self._access(connection, project, actor, workspace, capability='edit', lock=True)
            previous = connection.execute(select(workspace_requests.c.response).where(workspace_requests.c.id == record['id'])).scalar_one()
            if previous:
                return json.loads(previous)
            try:
                self.version(row, version)
                if self.projects._branch(connection, project, row['branch_id'])['head_revision'] != base_revision:
                    raise PlannerError('REVISION_CONFLICT', 'Принятая ревизия изменилась')
                origin, declaration, files = self._parameter_source(project, actor, row, base_revision, object_name)
                if set(values) - set(origin['parameters']):
                    raise PlannerError('SOURCE_PARAMETER_UNDECLARED', 'Параметр не объявлен генератором')
                access = self._access(connection, project, actor)
                revision = self.projects._revision(connection, project, base_revision)
                snapshot = self.projects._snapshot(project, revision).to_dict()['items']
                if auto_names:
                    _, entries = parse(declaration, files, selected=origin['parameters'])
                    values = dict(values)
                    taken = set(snapshot)
                    for key, entry in entries.items():
                        if key in values or not any(t['path'] == ['name'] for t in entry.get('targets', [])):
                            continue
                        current = entry['value']
                        if not isinstance(current, str) or current not in taken:
                            continue
                        root = re.sub(r'-v[0-9]+$', '', current)
                        number = 2
                        while f'{root}-v{number}' in taken:
                            number += 1
                        values[key] = f'{root}-v{number}'
                        taken.add(values[key])
                for key in values:
                    targets = origin['parameters'][key].get('targets', [])
                    if 'overrides' in origin['parameters'][key]:
                        targets = [origin['parameters'][key]['overrides']]
                    if not targets:
                        require(access, 'edit', path='')
                    for target in targets:
                        name = origin['bindings'][target['binding']]
                        path, _ = resolve_target(snapshot.get(name), target['path'])
                        require(access, 'edit', path=encode(('items', name, *map(str, path))))
                repository = self.repository(project, workspace)
                updated, updated_files, parameters = patch(declaration, files, values, origin['bindings'])
                parameters = {key: parameters[key] for key in origin['parameters']}
                from aps_app.code.collection_overrides import load_bases, validate_values
                validate_values(parameters, load_bases(self.projects.store, project, origin), values)
                changes = {path: text for path, text in updated_files.items() if text != files[path]}
                if updated != declaration:
                    changes['aps-project.json'] = json.dumps(updated, ensure_ascii=False, indent=2) + '\n'
                commit = repository.prepare_files(changes, base=row['head_commit'], actor=actor, request_id=record['id']) if changes else row['head_commit']
            except PlannerError as error:
                return self._finish(connection, record, {'status': 'conflict' if error.code in {'WORKSPACE_CONFLICT', 'REVISION_CONFLICT', 'PREPARATION_STALE'} else 'invalid',
                    'code': error.code, 'message': error.message, 'details': error.details, 'request_id': record['id']})
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(head_commit=commit, version=version + 1, updated_at=time.time()))
            return self._finish(connection, record, {'status': 'saved', 'version': version + 1, 'code_commit': commit,
                'request_id': record['id'], 'requires_preparation': True, 'parameters': parameters})

    def _prepared_job(self, project, actor, workspace, job_id, output_name):
        if self.projects.jobs is None:
            raise PlannerError('PREPARATION_JOB_REQUIRED', 'Служба заданий не настроена')
        result = self.job(project, actor, workspace, job_id, result=True)
        job = self.projects.jobs.queue.get(job_id)
        value = result['result']
        if job['operation'] != 'run_script' or not value or value.get('format_id') != RESULT:
            raise PlannerError('PREPARATION_JOB_REQUIRED', 'Нужен завершённый RunScript этой рабочей области')
        raw = value.get('artifacts', {}).get(output_name)
        if raw is None:
            raise PlannerError('PREPARATION_OUTPUT_REQUIRED', 'Выход подготовки не объявлен этим заданием')
        ref = ArtifactRef.from_dict(raw)
        if ref.role != 'script-output' or ref.media_type != 'application/json' or ref.size_bytes > MAX_BYTES:
            raise PlannerError('PREPARATION_OUTPUT_INVALID', 'Нужен JSON-выход подготовки не более 4 MiB')
        with self.database.transaction() as connection:
            self._access(connection, project, actor, workspace)
            revision = self.projects._revision(connection, project, result['revision'])
            snapshot = self.projects._snapshot(project, revision)
        definition = snapshot.get_item(job['object_name'])
        if value['data']['code_ref'] != definition.data['code_ref']:
            raise PlannerError('PREPARATION_INTEGRITY', 'Результат не соответствует закреплённой программе')
        bundle = load_bundle(self.projects.store, project, definition.data['code_ref'])
        page_refs = {}
        def read_page(name):
            if name == output_name or name not in definition.data['outputs'] or name not in value['artifacts']:
                raise PlannerError('PREPARATION_OUTPUT_REQUIRED', 'Страница должна быть отдельным выходом этого задания', output=name)
            page = ArtifactRef.from_dict(value['artifacts'][name])
            if page.role != 'script-output' or page.media_type != 'application/json' or page.size_bytes > 1024**2:
                raise PlannerError('PREPARATION_OUTPUT_INVALID', 'Страница должна быть объявленным JSON-выходом до 1 MiB', output=name)
            page_refs[name] = page.to_dict()
            return self.projects.store.read_artifact(project, page)
        prepared = prepared_document(self.projects.store.read_artifact(project, ref), read_page=read_page)
        entities, bindings = prepared['entities'], prepared.get('bindings', {})
        parameters, generator_id, collections = {}, None, {}
        if 'aps-project.json' in bundle['files']:
            from aps_app.code.project_source import manifest, source_paths
            from aps_app.code.parameters import parse, public, verify_snapshot
            def code(path):
                if path not in bundle['files']:
                    raise PlannerError('SOURCE_PARAMETER_INVALID', 'Файл manifest не включён в code bundle', path=path)
                return self.projects.store.read_artifact(project, ArtifactRef.from_dict(bundle['files'][path])).decode('utf-8')
            declaration = manifest(code('aps-project.json'))
            from aps_app.code.preparation_source import check_bundle_sources
            check_bundle_sources(declaration, bundle)
            from aps_app.code.generators import selected, parameter_ids
            generator_id = selected(declaration, definition.data['entrypoint'])
            if declaration.get('parameters'):
                files = {path: code(path) for path in source_paths(declaration)}
                _, entries = parse(declaration, files)
                entries = {key: entries[key] for key in parameter_ids(declaration, generator_id)}
                verify_snapshot(entries, entities, bindings, collections=prepared.get('collections', {}))
                parameters = public(entries)
        from aps_app.code.collection_overrides import capture
        collections = capture(self.projects.store, project, parameters, prepared.get('collections', {}))
        allowed = {digest(item.to_dict()) for item in artifact_references(snapshot.to_dict())}
        allowed.update(digest(item) for item in value['artifacts'].values())
        if any(digest(item.to_dict()) not in allowed for item in artifact_references([entities, prepared.get('collections', {})])):
            raise PlannerError('PREPARATION_ARTIFACT_FORBIDDEN', 'Все ArtifactRef должны быть закреплёнными входами или объявленными выходами задания')
        context = result['manifest']['provenance']['experiment_revision']['workspace']
        request = self.projects.jobs.read_request(job)
        runtime = request.get('provenance', {}).get('environment') or {}
        from aps_app.code.generator_inputs import actual, verify
        execution = actual(definition.data, runtime.get('manifest_digest'))
        expected = verify(self.projects.store, project, definition.data, bundle=bundle)
        if expected is not None and digest(expected) != digest(execution):
            raise PlannerError('SOURCE_GENERATOR_EXECUTION_MISMATCH', 'Задание подготовки использовало другие входы или окружение')
        producer = {'job_id': job_id, 'source_revision': result['revision'], 'code_commit': context['code_commit'],
            'code_ref': definition.data['code_ref'], 'output_ref': raw, 'output_name': output_name,
            'entrypoint': definition.data['entrypoint'], 'argv': definition.data['argv'], 'seed': definition.data['seed'],
            'run_manifest_ref': self.projects.store.put_artifact(project, json_bytes(result['manifest']), role='preparation-run-manifest').to_dict(),
            'scientific_validation': 'not_performed', 'parameters': parameters, 'bindings': bindings,
            'generator_id': generator_id, 'collections': collections, 'execution': execution,
            'runtime': {key: runtime[key] for key in ('id', 'revision', 'manifest_digest', 'catalog_digest') if key in runtime},
            'execution_binding': 'declared' if expected is not None else 'recorded_only'}
        if page_refs:
            producer['collection_page_refs'] = page_refs
        return {'entities': entities, 'producer': producer, 'files': bundle['files']}

    def _preparation_current(self, row, document):
        repository = self.repository(row['project_id'], row['id']); files = repository.files(row['head_commit'])
        changed = [name for name, ref in document['files'].items() if name not in files
            or source_hash(repository.content(row['head_commit'], name)) != ref['sha256']]
        if changed:
            raise PlannerError('PREPARATION_STALE', 'Код изменился после подготовки; выполните новое задание', files=changed)

    @staticmethod
    def _prepared_changes(snapshot, entities, source_guard):
        current = snapshot.to_dict()['items']; allowed = Configure.configurable_types()
        changes, normalized = [], []
        for row in entities:
            source_guard(row)
            try:
                entity = allowed[row['type']].from_dict(row).to_dict()
            except (ValueError, TypeError, KeyError) as error:
                raise PlannerError('PREPARATION_INVALID', 'Некорректная конфигурация', object_name=row.get('name')) from error
            previous = current.get(row['name'])
            state = 'new' if previous is None else 'unchanged' if digest(previous) == digest(entity) else 'conflict'
            changes.append({'name': row['name'], 'type': row['type'], 'state': state, 'sha256': digest(entity)})
            normalized.append(entity)
        return changes, normalized

    def preparation_preview(self, project, actor, workspace, *, version, base_revision, job_id, output_name,
                            request_key, source_guard):
        if any(not isinstance(value, str) or not value for value in (base_revision, job_id, output_name)):
            raise PlannerError('INPUT_INVALID', 'Нужны base_revision, job_id и output_name')
        payload = {'kind': 'prepared_preview', 'version': version, 'base_revision': base_revision,
                   'job_id': job_id, 'output_name': output_name}
        # Read the verified immutable result outside the write transaction.
        self.read(project, actor, workspace)
        document = self._prepared_job(project, actor, workspace, job_id, output_name)
        def prepare(row):
            self.version(row, version)
            self._preparation_current(row, document)
            with self.database.transaction() as connection:
                if self.projects._branch(connection, project, row['branch_id'])['head_revision'] != base_revision:
                    raise PlannerError('REVISION_CONFLICT', 'Ветка изменилась до проверки снимка')
                revision = self.projects._revision(connection, project, base_revision)
                snapshot = self.projects._snapshot(project, revision)
                access = self._access(connection, project, actor)
                for entity in document['entities']:
                    require(access, 'edit', path=encode(('items', entity['name'])))
            changes, _ = self._prepared_changes(snapshot, document['entities'], source_guard)
            frozen = document | {'version': version, 'base_revision': base_revision, 'code_commit': row['head_commit']}
            ref = self.projects.store.put_artifact(project, json_bytes(frozen), role='prepared-input-preview')
            return {'reference': ref.to_dict(), 'summary': {'status': 'conflicted' if any(row['state'] == 'conflict' for row in changes) else 'ready',
                'version': version, 'base_revision': base_revision, 'producer': document['producer'], 'entities': changes,
                'validated': False}}
        record, _ = self._request(project, actor, workspace, request_key, payload, prepare=prepare)
        if record['response']:
            return json.loads(record['response'])
        with self.database.transaction(write=True) as connection:
            self._access(connection, project, actor, workspace, capability='edit', lock=True)
            previous = connection.execute(select(workspace_requests.c.response).where(workspace_requests.c.id == record['id'])).scalar_one()
            if previous:
                return json.loads(previous)
            prepared = json.loads(record['payload'])['prepared']
            return self._finish(connection, record, prepared['summary'] | {'request_id': record['id']})

    def preparation_document(self, project, actor, workspace, request_id):
        with self.database.transaction() as connection:
            self._access(connection, project, actor, workspace)
            row = connection.execute(select(workspace_requests).where(workspace_requests.c.id == request_id,
                workspace_requests.c.workspace_id == workspace, workspace_requests.c.user_id == actor)).mappings().first()
            if row is None:
                raise PlannerError('DRAFT_NOT_FOUND', 'Снимок подготовки не найден')
            payload = json.loads(row['payload'])
            if payload['client'].get('kind') != 'prepared_preview':
                raise PlannerError('DRAFT_NOT_FOUND', 'Нужен снимок подготовки')
        ref = ArtifactRef.from_dict(payload['prepared']['reference'])
        return json.loads(self.projects.store.read_artifact(project, ref))

    def preparation_apply(self, project, actor, workspace, preview_id, *, version, request_key, source_guard):
        payload = {'kind': 'prepared_apply', 'preview_id': preview_id, 'version': version}
        record, _ = self._request(project, actor, workspace, request_key, payload)
        if record['response']:
            return json.loads(record['response'])
        document = self.preparation_document(project, actor, workspace, preview_id)
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            row = self._access(connection, project, actor, workspace, capability='edit', lock=True)
            previous = connection.execute(select(workspace_requests.c.response).where(workspace_requests.c.id == record['id'])).scalar_one()
            if previous:
                return json.loads(previous)
            try:
                self.version(row, version)
                if document['version'] != version or document['code_commit'] != row['head_commit']:
                    raise PlannerError('WORKSPACE_CONFLICT', 'После проверки изменились личные файлы')
                self._preparation_current(row, document)
                branch = self.projects._branch(connection, project, row['branch_id'])
                if branch['protected'] or branch['owner'] != actor:
                    raise PlannerError('BRANCH_PROTECTED', 'Снимок принимается только в личную рабочую ветвь')
                if branch['head_revision'] != document['base_revision']:
                    raise PlannerError('REVISION_CONFLICT', 'После проверки изменилась ветвь')
                revision = self.projects._revision(connection, project, document['base_revision'])
                snapshot = self.projects._snapshot(project, revision)
                before = snapshot.to_dict(); access = self._access(connection, project, actor)
                changes, entities = self._prepared_changes(snapshot, document['entities'], source_guard)
                if any(item['state'] == 'conflict' for item in changes):
                    raise PlannerError('PREPARATION_NAME_CONFLICT', 'Изменённым конфигурациям нужны новые имена; существующие не перезаписываются')
                journal = self.projects.store.project_path(project) / 'runs' / ('preparation-' + record['id']) / 'journal.json'
                documents, graphs = {}, []
                with MissionPlanner(snapshot, plugins=self.projects.plugins, artifact_store=self.projects.store, journal_path=journal) as planner:
                    for change, entity in zip(changes, entities, strict=True):
                        require(access, 'edit', path=encode(('items', entity['name'])))
                        if change['state'] == 'new':
                            response = planner.configure(snapshot, entity=entity, raise_on_error=False)
                            if not response.ok:
                                raise PlannerError('CONFIGURATION_INVALID', 'MSB отклонил подготовленную конфигурацию', object_name=entity['name'])
                            if entity['type'] == 'PipelineDefinition':
                                graphs.append(generate(snapshot.get_item(entity['name']).to_dict()).document() | {'generated_from_snapshot': True})
                        actual = snapshot.get_item(entity['name']).to_dict()
                        documents[entity['name']] = document['producer'] | {'format_id': 'aps-prepared-origin-1.0',
                            'prepared_entity_hash': digest(entity), 'entity_hash': digest(actual)}
                validate_publications(snapshot, previous=before)
                for path in changed_paths(before, snapshot.to_dict()):
                    if path == '/items/metadata/provenance/published_versions' or path.startswith('/items/metadata/provenance/published_versions/'):
                        continue
                    require(access, 'edit', path=path)
            except PlannerError as error:
                status = 'conflict' if error.code in {'WORKSPACE_CONFLICT', 'REVISION_CONFLICT', 'PREPARATION_NAME_CONFLICT'} else 'invalid'
                return self._finish(connection, record, {'status': status, 'code': error.code, 'request_id': record['id']})
            journal_ref = self.projects.store.put_artifact_file(project, journal, role='revision-journal') if journal.is_file() else None
            accepted = self.projects._publish(connection, snapshot, actor, parent_id=document['base_revision'], journal_ref=journal_ref,
                prepared_documents=documents, source_documents=graphs)
            connection.execute(update(branches).where(branches.c.project_id == project, branches.c.id == row['branch_id']).values(head_revision=accepted))
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(
                base_revision=accepted, version=version + 1, updated_at=time.time()))
            self.projects._event(connection, project, 'revision.changed', row['branch_id'], accepted)
            return self._finish(connection, record, {'status': 'accepted', 'revision': accepted, 'workspace_version': version + 1,
                'request_id': record['id'], 'objects': [entity['name'] for entity in entities], 'producer': document['producer']})
