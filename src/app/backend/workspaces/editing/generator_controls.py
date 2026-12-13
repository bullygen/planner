"""Read and edit a prepared object's user-owned generator; reuse script commands."""

import json
import time
from copy import deepcopy

from sqlalchemy import update

from aps_app.projects.code.preparation.generator_inputs import FIELDS, actual, validate
from aps_app.projects.code.project_manifest import MANIFEST, declared_paths, manifest
from aps_app.db.schema import workspaces
from aps_app.projects.access import require
from aps_app.scripts.spec import load_bundle
from planner.domain import ArtifactRef
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.domain.content import digest


class GeneratorControls:
    def _generator_document(self, project, actor, row, base_revision, object_name):
        origin = self.projects.read_preparation(project, row['branch_id'], actor,
            object_name=object_name, revision=base_revision)
        if origin['status'] != 'prepared_snapshot' or self.projects.jobs is None:
            raise PlannerError('PREPARATION_REQUIRED', 'Нужен снимок с сохранённым заданием подготовки')
        definition_name = origin.get('fork_definition')
        source_revision = base_revision
        if definition_name is None:
            job = self.projects.jobs.queue.get(origin['job_id'])
            if job is None or job['project_id'] != project or job['operation'] != 'run_script':
                raise PlannerError('PREPARATION_JOB_REQUIRED', 'Исходное задание подготовки недоступно')
            definition_name, source_revision = job['object_name'], origin['source_revision']
        with self.database.transaction() as connection:
            revision = self.projects._revision(connection, project, source_revision)
            definition = self.projects._snapshot(project, revision).get_item(definition_name)
        if definition.data['code_ref'] != origin['code_ref']:
            raise PlannerError('PREPARATION_INTEGRITY', 'Программа подготовки не совпала с происхождением')
        repository = self.repository(row['project_id'], row['id']); available = repository.files(row['head_commit'])
        description = manifest(repository.content(row['head_commit'], MANIFEST)) if MANIFEST in available else None
        identity = origin.get('generator_id')
        if identity is not None and (description is None or identity not in description.get('generators', {})):
            raise PlannerError('SOURCE_GENERATOR_INVALID', 'Генератор отсутствует в личном manifest')
        generator = description['generators'][identity] if identity is not None else None
        bundle = load_bundle(self.projects.store, project, origin['code_ref'])
        if description is None:
            paths = set(bundle['files'])
        else:
            paths = {MANIFEST, *declared_paths(description)}
            explicit_data = any('data_files' in value or 'execution' in value for value in description.get('generators', {}).values())
            if not explicit_data:
                paths.update(path for path in bundle['files'] if not path.endswith('.py'))
        missing = sorted(paths - available.keys())
        if missing:
            raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Восстановите объявленные файлы подготовки', files=missing)
        configuration = {key: deepcopy(value) for key, value in definition.data.items() if key != 'code_ref'}
        configuration['files'] = sorted(paths)
        execution = (generator or {}).get('execution') or origin.get('execution')
        if execution is None:
            # The trusted origin owns this immutable manifest. Reading a form
            # must not rehash every scientific input of the original job.
            ref = ArtifactRef.from_dict(origin['run_manifest_ref'])
            if ref.size_bytes > 4 * 1024**2:
                raise PlannerError('SOURCE_GENERATOR_LIMIT', 'Manifest подготовки превышает предел просмотра')
            saved = json.loads(self.projects.store.read_artifact(project, ref))
            execution = actual(definition.data, (saved.get('provenance', {}).get('environment') or {}).get('manifest_digest'))
        if generator:
            configuration['entrypoint'] = generator['entrypoint']
        configuration.update({key: deepcopy(execution[key]) for key in FIELDS})
        return origin, description, identity, configuration, execution

    def _preparation_branch(self, connection, project, row, base_revision):
        branch = self.projects._branch(connection, project, row['branch_id'])
        if branch['head_revision'] != base_revision:
            raise PlannerError('REVISION_CONFLICT', 'Принятая ревизия изменилась')
        return branch

    def _save_preparation(self, project, actor, workspace, request_key, payload, prepare):
        """Save the generator draft once. Only a later preparation can change the accepted world."""
        def save(connection, row, record):
            version = payload['version']
            try:
                self.version(row, version)
                changes, result = prepare(connection, row)
                commit = row['head_commit']
                if changes:
                    commit = self.repository(project, workspace).prepare_files(
                        changes, base=commit, actor=actor, request_id=record['id'])
            except PlannerError as error:
                conflict = error.symbol in {'WORKSPACE_CONFLICT', 'REVISION_CONFLICT'} or (
                    payload['kind'] == 'source_parameters' and error.symbol == 'PREPARATION_STALE')
                return self._finish(connection, record, {'status': 'conflict' if conflict else 'invalid',
                    'code': error.code, 'message': error.message, 'details': error.details, 'request_id': record['id']})
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(
                head_commit=commit, version=version + 1, updated_at=time.time()))
            return self._finish(connection, record, {'status': 'saved', 'version': version + 1,
                'code_commit': commit, 'request_id': record['id'], 'requires_preparation': True, **result})

        return self._edit_request(project, actor, workspace, request_key, payload, save)

    def generator_state(self, project, actor, workspace, *, base_revision, object_name):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            branch = self._preparation_branch(connection, project, row, base_revision)
            access = self._access(connection, project, actor)
        origin, description, identity, configuration, execution = self._generator_document(project, actor, row, base_revision, object_name)
        return {'version': row['version'], 'base_revision': base_revision, 'code_commit': row['head_commit'],
            'generator_id': identity, 'configuration': configuration, 'execution': execution,
            'data_files': description['generators'][identity].get('data_files', []) if identity is not None else [],
            'output_name': origin['output_name'], 'source_job': origin['job_id'],
            'capabilities': access['capabilities'], 'protected': branch['protected'],
            'full_edit': 'edit' in access['capabilities'] and '' in access['write_paths'],
            'execution_editable': identity is not None and 'edit' in access['capabilities'] and '' in access['write_paths']}

    def patch_generator(self, project, actor, workspace, *, version, base_revision, object_name, execution, request_key):
        payload = {'kind': 'generator_execution', 'version': version, 'base_revision': base_revision,
                   'object_name': object_name, 'execution': execution}

        def prepare(connection, row):
            validate(execution)
            self._preparation_branch(connection, project, row, base_revision)
            access = self._access(connection, project, actor)
            require(access, 'edit', path='')
            _, description, identity, _, _ = self._generator_document(project, actor, row, base_revision, object_name)
            if identity is None:
                raise PlannerError('SOURCE_GENERATOR_UNDECLARED', 'Сначала объявите генератор в manifest проекта')
            revision = self.projects._revision(connection, project, base_revision)
            snapshot = self.projects._snapshot(project, revision)
            allowed = {digest(ref.to_dict()) for ref in artifact_references(snapshot.to_dict())}
            if any(digest(ref) not in allowed for ref in execution['inputs'].values()):
                raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Вход должен принадлежать разрешённой ревизии')
            description['generators'][identity]['execution'] = deepcopy(execution)
            manifest(description)
            changes = {MANIFEST: json.dumps(description, ensure_ascii=False, indent=2) + '\n'}
            return changes, {'execution': execution}

        return self._save_preparation(project, actor, workspace, request_key, payload, prepare)
