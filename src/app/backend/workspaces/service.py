"""Private Git workspaces, checked graph publication and the existing job queue."""

import io
import json
import re
import time
import uuid
import zipfile

from sqlalchemy import insert, select, update

from aps_app.projects.code import physical_sources
from aps_app.projects.code.managed import parse, source_hash
from aps_app.projects.code.storage import read_source
from aps_app.db.schema import jobs, workspace_requests, workspace_runs, workspaces
from aps_app.projects.access import require
from aps_app.workspaces.source.git import CodeRepository, file_path
from aps_app.workspaces.source.merges import SourceMerges
from aps_app.workspaces.editing.preparation import PreparedInputs
from planner import MissionPlanner
from planner.domain import PipelineDefinition
from planner.errors import PlannerError
from planner.workflow import pipeline_operation, validate_pipeline
from planner.domain.content import digest, json_bytes


EMPTY_PROGRAM = '# Пользовательская программа APS\n'


def wire(value):
    return json_bytes(value).decode()


class Workspaces(SourceMerges, PreparedInputs):
    def __init__(self, projects):
        self.projects, self.database = projects, projects.database
        self.root = projects.store.root / 'services' / 'workspaces'


    def _access(self, connection, project, actor, workspace=None, *, capability='read', lock=False):
        _, access = self.projects._access(connection, project, actor, lock=lock)
        require(access, capability)
        require(access, 'read', path='')
        if workspace is None:
            return access
        row = connection.execute(select(workspaces).where(workspaces.c.id == workspace,
            workspaces.c.project_id == project, workspaces.c.user_id == actor)).mappings().first()
        if row is None:
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена или недоступна')
        return dict(row)

    def repository(self, project, identifier):
        if not re.fullmatch('[a-f0-9]{32}', identifier):
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
        from aps_app.projects.git_storage import git_path
        return CodeRepository(git_path(self.projects.store, project, 'workspaces/' + identifier + '.git',
                                       self.root / (identifier + '.git')))

    @staticmethod
    def version(row, expected):
        if type(expected) is not int or expected < 1:
            raise PlannerError('WORKSPACE_VERSION_INVALID', 'Нужна целая версия рабочей области')
        if expected != row['version']:
            raise PlannerError('WORKSPACE_CONFLICT', 'Рабочая область изменилась; черновик сохранён',
                               expected_version=expected, current_version=row['version'])

    def describe(self, row):
        files = self.repository(row['project_id'], row['id']).files(row['head_commit'])
        empty_program = (row['version'] == 1 and set(files) == {'main.py'}
                         and self.repository(row['project_id'], row['id']).content(row['head_commit'], 'main.py') == EMPTY_PROGRAM)
        return {**row, 'files': files, 'empty_program': empty_program, 'project_manifest': 'aps-project.json' if 'aps-project.json' in files else None}

    @staticmethod
    def _registered_files(connection, project, edits, repo=None, head=None):
        from aps_app.projects.code.physical_sources import update_file_choices
        from aps_app.projects.inputs.uploads import registered_files

        if not isinstance(edits, dict):
            return {}
        paths = repo.files(head) if repo is not None else edits
        def content(path):
            return edits[path] if path in edits else repo.content(head, path)
        manifest_path = 'aps-project.json'
        if manifest_path not in edits and manifest_path not in paths:
            return {}
        try:
            desc = json.loads(content(manifest_path))
        except (ValueError, TypeError):
            return {}
        worlds = desc.get('physical_worlds') if isinstance(desc, dict) else None
        if not isinstance(worlds, dict):
            return {}
        sidecars = {}
        for name in worlds.values():
            if isinstance(name, str):
                path = name + '_inputs.json'
                source = name + '.py'
                if (path in edits or path in paths) and (source in edits or source in paths):
                    sidecars[path] = content(path), content(source)
        if not sidecars:
            return {}
        from aps_app.workspaces.source.git import MAX_TREE
        unchanged_bytes = sum(meta['bytes'] for path, meta in paths.items() if repo is not None and path not in edits)
        edited_bytes = sum(len(text.encode()) for text in edits.values() if isinstance(text, str))
        return update_file_choices(sidecars, registered_files(connection, project), remaining=MAX_TREE-unchanged_bytes-edited_bytes)

    @staticmethod
    def _personal_branch(project, branch, actor):
        return select(workspaces).where(workspaces.c.project_id == project,
            workspaces.c.branch_id == branch, workspaces.c.user_id == actor)

    def existing_id(self, project, branch, actor):
        """Discover the caller's saved files without creating or updating a repository."""
        with self.database.transaction() as connection:
            self._access(connection, project, actor)
            return connection.scalar(self._personal_branch(project, branch, actor).with_only_columns(workspaces.c.id))

    def create(self, project, branch, actor, *, revision, graph_name, prepared_object=None):
        if any(not isinstance(value, str) or not value for value in (branch, revision)) or not isinstance(graph_name, str):
            raise PlannerError('INPUT_INVALID', 'Нужны ветвь, ревизия и имя принятого графа')
        if prepared_object is not None and (not isinstance(prepared_object, str) or not prepared_object or graph_name):
            raise PlannerError('INPUT_INVALID', 'Выберите либо граф, либо исходник подготовленного объекта')
        with self.database.transaction() as connection:
            self._access(connection, project, actor)
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            access = self._access(connection, project, actor, lock=True)
            current = self.projects._branch(connection, project, branch)
            previous = connection.execute(self._personal_branch(project, branch, actor)).mappings().first()
            if previous and (not graph_name or previous['graph_name']):
                row = dict(previous)
                if graph_name and row['graph_name']:
                    row = self._upgrade_physics(connection, row, access)
                    repository = self.repository(project, row['id'])
                    choices = self._registered_files(connection, project, {}, repository, row['head_commit'])
                    if choices:
                        commit = repository.prepare_files(choices, base=row['head_commit'], actor=actor, request_id='input-files')
                        updates = dict(head_commit=commit, version=row['version']+1, updated_at=time.time())
                        connection.execute(update(workspaces).where(workspaces.c.id == row['id']).values(**updates))
                        row.update(updates)
                return self.describe(row)
            if previous:
                # The board can acquire its first program after the user saved a sketch.
                # Only the initial placeholder may be replaced. Keep the private Git tree.
                repository = self.repository(project, previous['id'])
                paths = repository.files(previous['head_commit'])
                if ('main.py' not in paths
                        or repository.content(previous['head_commit'], 'main.py') != EMPTY_PROGRAM):
                    return self.describe(previous)
            if current['head_revision'] != revision:
                raise PlannerError('REVISION_CONFLICT', 'Ветка изменилась до создания рабочей области')
            original = self.projects._revision(connection, project, revision)
            snapshot = self.projects._snapshot(project, original)
            source = (read_source(self.projects, project, original, snapshot, access, graph_name, connection=connection) if graph_name else
                      {'source_text': EMPTY_PROGRAM, 'source_hash': ''})
            if prepared_object is not None:
                from aps_app.scripts.spec import load_bundle
                from planner.domain import ArtifactRef
                origin = self.projects.read_preparation(project, branch, actor, object_name=prepared_object, revision=revision)
                if origin['status'] != 'prepared_snapshot':
                    raise PlannerError('PREPARATION_REQUIRED', 'У объекта нет закреплённого генератора')
                bundle = load_bundle(self.projects.store, project, origin['code_ref'])
                files = {path: self.projects.store.read_artifact(project, ArtifactRef.from_dict(ref)).decode('utf-8') for path, ref in bundle['files'].items()}
                applied_hash = ''
            elif source.get('format_id') == 'aps-project-source-2.0':
                source = physical_sources.attach(source, lambda name: snapshot.get_item(name).to_dict(),
                                prepared=json.loads(original['prepared_refs']))
                declaration = source.get('manifest_text')
                if declaration is None or json.loads(declaration) != source['manifest']:
                    declaration = wire(source['manifest'])
                files = {**source['files'], 'aps-project.json': declaration}
                from aps_app.projects.code.embedded import replace
                from aps_app.projects.code.project_source import symbol
                entry = symbol(source['manifest']['entrypoint'])[0]
                files[entry] = replace(files[entry], source['manifest'])
                applied_hash = source['bundle_hash'] if files[entry] == source['files'][entry] else ''
            else:
                files = {'workflow.py' if graph_name else 'main.py': source['source_text']}
                applied_hash = source['source_hash']
            files.update(self._registered_files(connection, project, files))
            if previous:
                if (set(files) & paths.keys()) - {'main.py'}:
                    return self.describe(previous)
                commit = repository.prepare_files(files, base=previous['head_commit'], actor=actor, request_id='first-program')
                updates = dict(head_commit=commit, version=previous['version']+1, updated_at=time.time(),
                               graph_name=graph_name, base_revision=revision, applied_revision=revision,
                               applied_source_hash=applied_hash)
                connection.execute(update(workspaces).where(workspaces.c.id == previous['id']).values(**updates))
                return self.describe(dict(previous) | updates)
            identifier, now = uuid.uuid4().hex, time.time()
            commit = self.repository(project, identifier).prepare_files(files,
                base=None, actor=actor, request_id='initial')
            row = {'id': identifier, 'project_id': project, 'branch_id': branch, 'user_id': actor,
                'base_revision': revision, 'head_commit': commit, 'version': 1, 'graph_name': graph_name,
                'applied_revision': revision, 'applied_source_hash': applied_hash,
                'created_at': now, 'updated_at': now}
            connection.execute(insert(workspaces).values(**row))
            return self.describe(row)

    def _upgrade_physics(self, connection, row, access):
        from aps_app.projects.code.project_source import MANIFEST
        repository = self.repository(row['project_id'],row['id'])
        paths = repository.files(row['head_commit'])
        if MANIFEST not in paths:
            return row
        try:
            description = json.loads(repository.content(row['head_commit'], MANIFEST))
            if description.get('physical_worlds') or 'project' not in description.get('sections', {}):
                return row
            local = self.projection(row).document()
        except (ValueError,PlannerError):
            return row  # Keep a private unfinished Python edit intact.
        revision = self.projects._revision(connection,row['project_id'],row['applied_revision'])
        project = self.projects._snapshot(row['project_id'],revision)
        current=read_source(self.projects,row['project_id'],revision,project,access,row['graph_name'],connection=connection)
        if current.get('bindings') != local['bindings']:
            return row  # Never migrate a draft whose input names have changed.
        prepared = json.loads(revision['prepared_refs'])
        get = physical_sources.draft_inputs(project)
        new = physical_sources.attach(local, get, paths, prepared=prepared)
        if 'physical_worlds' not in new['manifest']:
            return row
        changes={path:text for path,text in new['files'].items() if local['files'].get(path)!=text}
        changes[MANIFEST]=wire(new['manifest'])
        commit=repository.prepare_files(changes,base=row['head_commit'],actor=row['user_id'],request_id='physical-worlds')
        updated={'head_commit':commit,'version':row['version']+1,'updated_at':time.time()}
        if current.get('bundle_hash')==row['applied_source_hash']:
            updated['applied_source_hash']=physical_sources.attach(current,get,paths,prepared=prepared).get('bundle_hash',row['applied_source_hash'])
        connection.execute(update(workspaces).where(workspaces.c.id==row['id']).values(**updated))
        return row|updated

    def read(self, project, actor, workspace):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            head = self.projects._branch(connection, project, row['branch_id'])['head_revision']
            revision = self.projects._revision(connection, project, head)
            active = self.projects._active_workflow(connection, revision, self.projects._snapshot(project, revision).to_dict())
            return self.describe(row) | {'current_project_revision': head, 'active_workflow': active}

    def history(self, project, actor, workspace, *, revision=None, limit=25):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            return self.repository(project, workspace).history(row['head_commit'], revision, limit)

    def git_revision(self, project, actor, workspace, commit):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            return self.repository(project, workspace).revision(row['head_commit'], commit)

    def read_file(self, project, actor, workspace, path, *, revision=None):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            repository = self.repository(project, workspace)
            selected = row['head_commit'] if revision is None else revision
            if not repository.contains(selected, row['head_commit']):
                raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Версия отсутствует в истории рабочей области')
            text = repository.content(selected, file_path(path))
            return {'path': path, 'text': text, 'sha256': source_hash(text),
                    'version': row['version'], 'code_commit': selected}

    def save_sketch(self, project, actor, workspace, *, version, revision, request_key, **drawing):
        from aps_app.workspaces.editing.sketch import files_for_sketch, preserve_edits
        def prepare(connection, row, repository):
            branch = self.projects._branch(connection,project,row['branch_id'])
            if branch['head_revision'] != revision:
                raise PlannerError('REVISION_CONFLICT','Проект изменился во время передачи эскиза')
            snapshot = self.projects._snapshot(project,self.projects._revision(connection,project,revision))
            try:
                changes = files_for_sketch(**drawing, revision=revision, get=physical_sources.draft_inputs(snapshot))
                previous = {path:repository.content(row['head_commit'],path) for path in repository.files(row['head_commit'])
                            if path.startswith('sketch/')}
                preserve_edits(previous,changes)
                return changes
            except PlannerError:
                raise
            except (KeyError,IndexError,TypeError,SyntaxError,ValueError) as error:
                raise PlannerError('WORLD_SOURCE_INVALID','Проверьте мир и граф перед передачей эскиза') from error
        payload = {'kind':'sketch','version':version,'revision':revision,'drawing':drawing}
        return self._save_files(project,actor,workspace,version,request_key,payload,prepare,'Эскиз с доски')

    def read_sketch(self, project, actor, workspace):
        from aps_app.workspaces.editing.sketch import read_files
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            repository = self.repository(project,workspace)
            commit = row['head_commit']
            files = {path.removeprefix('sketch/'):repository.content(commit,path)
                     for path in repository.files(commit) if path.startswith('sketch/')}
            if 'board.json' not in files:
                raise PlannerError('DRAFT_NOT_FOUND','В рабочей области нет эскиза доски')
            try:
                revision = json.loads(files['board.json'])['revision']
                snapshot = self.projects._snapshot(project,self.projects._revision(connection,project,revision))
                return {**read_files(files, physical_sources.draft_inputs(snapshot)), 'version': row['version']}
            except (KeyError,IndexError,TypeError,SyntaxError,ValueError) as error:
                raise PlannerError('WORLD_SOURCE_INVALID','Проверьте Python-файлы эскиза в рабочей области') from error

    def selection(self, project, actor, workspace):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            if row['selection_id'] is None:
                return {'selection': None, 'current': False}
            response = connection.execute(select(workspace_requests.c.response).where(
                workspace_requests.c.id == row['selection_id'], workspace_requests.c.workspace_id == workspace,
                workspace_requests.c.user_id == actor)).scalar_one()
            selected = json.loads(response)['selection']
            branch = self.projects._branch(connection, project, row['branch_id'])
            return {'selection': selected, 'current': selected['code_commit'] == row['head_commit']
                    and selected['revision'] == branch['head_revision']}

    def share_selection(self, project, actor, workspace, *, version, base_revision, path, sha256, selection_range, request_key):
        from aps_app.workspaces.source.selection import source_range
        payload = {'kind': 'share_selection', 'version': version, 'base_revision': base_revision,
                   'path': path, 'sha256': sha256, 'range': selection_range}

        def selection(connection, row, record):
            try:
                self.version(row, version)
                branch = self.projects._branch(connection, project, row['branch_id'])
                if base_revision != branch['head_revision']:
                    raise PlannerError('REVISION_CONFLICT', 'Принятая ветвь изменилась')
                text = self.repository(project, workspace).content(row['head_commit'], file_path(path))
                if source_hash(text) != sha256:
                    raise PlannerError('SELECTION_STALE', 'Текст редактора отличается от сохранённого файла')
                selected = {'workspace_id': workspace, 'version': version, 'revision': base_revision,
                            'code_commit': row['head_commit'], 'file': path, 'sha256': sha256,
                            'position_encoding': 'utf-16', 'line_base': 0, 'range': source_range(text, selection_range)}
            except PlannerError as error:
                return self._finish(connection, record, {'status': 'conflict' if error.code in {
                    '1061_REVISION_CONFLICT', '1645_WORKSPACE_CONFLICT', '1189_SELECTION_STALE'} else 'invalid',
                    'code': error.code, 'message': error.message, 'request_id': record['id']})
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(selection_id=record['id']))
            return self._finish(connection, record, {'status': 'shared', 'selection': selected, 'request_id': record['id']})

        return self._edit_request(project, actor, workspace, request_key, payload, selection)

    def _request(self, project, actor, workspace, key, payload, *, capability='edit', prepare=None):
        if not isinstance(key, str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,80}', key):
            raise PlannerError('INPUT_INVALID', 'Нужен Idempotency-Key рабочей области')
        try:
            content = json_bytes(payload)
        except (TypeError, ValueError, UnicodeError) as error:
            raise PlannerError('INPUT_INVALID', 'Нужен конечный JSON с корректным UTF-8 текстом') from error
        if len(content) > 2 * 1024**2:
            raise PlannerError('WORKSPACE_REQUEST_LIMIT', 'Правка превышает 2 MiB')
        request_hash = digest(content)
        with self.database.transaction() as connection:
            self._access(connection, project, actor, workspace, capability=capability)
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            row = self._access(connection, project, actor, workspace, capability=capability, lock=True)
            previous = connection.execute(select(workspace_requests).where(workspace_requests.c.workspace_id == workspace,
                workspace_requests.c.user_id == actor, workspace_requests.c.request_key == key)).mappings().first()
            if previous:
                if previous['request_hash'] != request_hash:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другой правке рабочей области')
                return dict(previous), row
            prepared = prepare(row) if prepare else None
            # Reuse the canonical client JSON. The size limit excludes server preparation.
            document = '{"client":' + content.decode() + ',"prepared":' + wire(prepared) + '}'
            record = {'id': uuid.uuid4().hex, 'workspace_id': workspace, 'user_id': actor, 'request_key': key,
                'request_hash': request_hash, 'payload': document,
                'status': 'DRAFT', 'response': None, 'created_at': time.time()}
            connection.execute(insert(workspace_requests).values(**record))
            return record, row

    @staticmethod
    def _saved_response(connection, record):
        response = connection.execute(select(workspace_requests.c.response).where(
            workspace_requests.c.id == record['id'])).scalar_one()
        return json.loads(response) if response else None

    def _edit_request(self, project, actor, workspace, key, payload, edit):
        record, _ = self._request(project, actor, workspace, key, payload)
        if record['response']:
            return json.loads(record['response'])
        with self.projects.store.lock(project), self.database.transaction(write=True) as connection:
            row = self._access(connection, project, actor, workspace, capability='edit', lock=True)
            # Another writer can finish the same request before this transaction obtains the lock.
            saved = self._saved_response(connection, record)
            return saved if saved is not None else edit(connection, row, record)

    def _finish_once(self, project, actor, workspace, record, response, *, capability='edit'):
        with self.database.transaction(write=True) as connection:
            self._access(connection, project, actor, workspace, capability=capability, lock=True)
            saved = self._saved_response(connection, record)
            return saved if saved is not None else self._finish(connection, record, response)

    def _preview(self, project, actor, workspace, request_key, payload, prepare):
        record, _ = self._request(project, actor, workspace, request_key, payload, prepare=prepare)
        if record['response']:
            return json.loads(record['response'])
        summary = json.loads(record['payload'])['prepared']['summary']
        return self._finish_once(project, actor, workspace, record, summary | {'request_id': record['id']})

    @staticmethod
    def _finish(connection, record, response):
        connection.execute(update(workspace_requests).where(workspace_requests.c.id == record['id']).values(
            status=response['status'], response=wire(response)))
        return response

    def save(self, project, actor, workspace, *, version, changes, request_key, message=None):
        payload = {'kind':'save','version':version,'changes':changes, **({'message':message} if message is not None else {})}
        return self._save_files(project,actor,workspace,version,request_key,payload,lambda *_:changes,message)

    def copy_tutorial(self, project, actor, workspace, *, book, identifier, snapshot, directory, version, request_key):
        """Install the verified project as one versioned edit, without replacing personal changes."""
        if not isinstance(identifier, str) or not isinstance(snapshot, str) or not isinstance(directory, str):
            raise PlannerError('INPUT_INVALID', 'Укажите проект из справки, снимок и каталог назначения')
        prefix = file_path(directory) + '/' if directory else ''
        payload = {'kind':'copy_tutorial', 'version':version, 'identifier':identifier,
                   'snapshot':snapshot, 'directory':directory}

        def prepare(connection, row, repository):
            document = book.read(identifier, snapshot=snapshot)
            sources = book.project_files(document)
            changes = {file_path(prefix + path): text for path, text in sources.items()}
            head = row['head_commit']
            previous = repository.files(head)
            for path in previous.keys() & changes.keys():
                text = repository.content(head, path)
                if text == changes[path] or (path == 'main.py' and text == EMPTY_PROGRAM and not row['graph_name']):
                    continue
                raise PlannerError('WORKSPACE_PATH_EXISTS', 'Сохраните проект в другой папке', path=path)
            return changes

        return self._save_files(project, actor, workspace, version, request_key, payload, prepare, 'Проект из документации')

    def _save_files(self, project, actor, workspace, version, request_key, payload, prepare, message):

        def save_files(connection, row, record):
            try:
                self.version(row, version)
                from aps_app.workspaces.source.sync import synchronized_changes
                repository = self.repository(project,workspace)
                changes = prepare(connection,row,repository)
                synchronized = synchronized_changes(repository, row['head_commit'], changes)
                extra = self._registered_files(connection, project, synchronized, repository, row['head_commit'])
                if extra:
                    synchronized = {**synchronized, **extra}
                additional = [path for path, text in synchronized.items() if path not in changes or changes[path] != text]
                commit = repository.prepare_files(synchronized, base=row['head_commit'], actor=actor, request_id=record['id'],
                                                                 **({'message': message} if message is not None else {}))
            except PlannerError as error:
                return self._finish(connection, record, {'status': 'conflict' if error.code in {'1645_WORKSPACE_CONFLICT','1061_REVISION_CONFLICT'} else 'invalid',
                    'code': error.code, 'request_id': record['id'], 'current_version': row['version']})
            connection.execute(update(workspaces).where(workspaces.c.id == workspace).values(
                head_commit=commit, version=version + 1, updated_at=time.time()))
            return self._finish(connection, record, {'status': 'saved', 'version': version + 1,
                'code_commit': commit, 'request_id': record['id'], **({'synchronized_files': additional} if additional else {})})

        return self._edit_request(project, actor, workspace, request_key, payload, save_files)

    def _draft(self, connection, project, actor, workspace, request_id):
        self._access(connection, project, actor, workspace)
        row = connection.execute(select(workspace_requests).where(workspace_requests.c.id == request_id,
            workspace_requests.c.workspace_id == workspace, workspace_requests.c.user_id == actor)).mappings().first()
        if row is None:
            raise PlannerError('DRAFT_NOT_FOUND', 'Черновик не найден')
        return row, json.loads(row['payload'])

    def draft(self, project, actor, workspace, request_id):
        with self.database.transaction() as connection:
            row, payload = self._draft(connection, project, actor, workspace, request_id)
            return {'id': row['id'], 'status': row['status'], 'payload': payload['client'],
                    'response': json.loads(row['response']) if row['response'] else None}

    def projection(self, row, *, graph_name=None, edits=None):
        repository = self.repository(row['project_id'], row['id'])
        head = row['head_commit']
        edits = edits or {}
        def content(path):
            return edits[path] if path in edits else repository.content(head, path)
        if 'aps-project.json' in repository.files(head):
            from aps_app.projects.code.project_source import declared_paths, manifest, parse as parse_project
            description = manifest(content('aps-project.json'))
            files = {path: content(path) for path in declared_paths(description)}
            from aps_app.projects.code.embedded import check
            check(description, files)
            return parse_project(description, files, graph_name=graph_name)
        return parse(content('workflow.py'))

    def code_context(self, project, row, source):
        context = {'workspace_id': row['id'], 'code_commit': row['head_commit']}
        if hasattr(source, 'bundle_hash'):
            reference = self.projects.store.put_artifact(project, json_bytes(source.document()), role='workspace-project-source')
            return {**context, 'path': source.path, 'source_hash': source.bundle_hash,
                    'text_hash': source_hash(source.text), 'source_ref': reference.to_dict(),
                    'format_id': 'aps-project-source-2.0', 'source_files': ['aps-project.json', *source.files]}
        text = source if isinstance(source, str) else source.text
        reference = self.projects.store.put_artifact(project, text.encode(), role='workspace-source', media_type='text/x-python')
        return {**context, 'path': 'workflow.py', 'source_hash': source_hash(text), 'source_ref': reference.to_dict()}

    @staticmethod
    def _physical_updates(parsed, snapshot, description):
        # Only a blank branch can inherit the installed inputs. Never replace a user's model.
        if all(item.name == 'metadata' for item in snapshot.get_items()):
            from aps_app.projects.inputs.scenarios import initial_inputs
            seed = initial_inputs(description)
            if seed is not None:
                project, files = seed
                parsed, changes = physical_sources.updates(parsed, project)
                originals = {item.name: item.to_dict() for item in project.get_items() if item.name != 'metadata'}
                return parsed, originals | changes, files
        parsed, changes = physical_sources.updates(parsed, snapshot)
        return parsed, changes, {}

    def validate(self, project, actor, workspace, *, version, base_revision, bindings, source_guard):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            self.version(row, version)
            revision = self.projects._revision(connection, project, base_revision)
            snapshot = self.projects._snapshot(project, revision)
            parsed = self.projection(row)
            with MissionPlanner(snapshot, plugins=self.projects.plugins, artifact_store=self.projects.store) as planner:
                if hasattr(parsed, 'manifest') and parsed.manifest.get('physical_worlds'):
                    parsed, inputs, _ = self._physical_updates(parsed, snapshot, parsed.manifest)
                    physical_sources.configure_inputs(planner, inputs)
                effective_bindings = parsed.bindings if hasattr(parsed, 'bindings') else bindings
                if hasattr(parsed, 'bindings') and bindings and bindings != effective_bindings:
                    raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'bindings должны совпадать с manifest')
                if any(not isinstance(step, dict) or 'obj' not in step for step in parsed.entity['steps'].values()):
                    raise PlannerError('SOURCE_EXPLICIT_REFERENCE', 'У каждого шага нужен явный obj')
                source_guard(parsed.entity)
                if hasattr(parsed, 'manifest'):
                    from aps_app.projects.inputs.bound_inputs import verify_bound_inputs
                    verify_bound_inputs(self.projects, project, revision, snapshot, parsed.manifest, parsed.files, effective_bindings, connection=connection)
                validate_pipeline(planner, PipelineDefinition.from_dict(parsed.entity), bindings=effective_bindings, execution_kind='trainer')
            return {'status': 'valid', 'version': version, 'source_hash': source_hash(parsed.text),
                'projection_hash': parsed.bundle_hash if hasattr(parsed, 'bundle_hash') else source_hash(parsed.text),
                'source_path': parsed.path if hasattr(parsed, 'path') else 'workflow.py',
                'source_files': ['aps-project.json', *parsed.files] if hasattr(parsed, 'files') else ['workflow.py'],
                'bindings': effective_bindings, 'scope': 'selected_function_region' if hasattr(parsed, 'bundle_hash') else 'literal_pipeline',
                'entity': parsed.entity, 'source_map': parsed.source_map, 'opaque_ranges': parsed.opaque_ranges,
                'base_revision': base_revision, 'code_commit': row['head_commit']}

    def apply(self, project, actor, workspace, *, version, base_revision, graph_name, bindings, request_key, source_guard):
        payload = {'kind': 'apply', 'version': version, 'base_revision': base_revision, 'graph_name': graph_name, 'bindings': bindings}
        def prepare(row):
            # Preserve the exact file even if validation or a later CAS fails.
            self.version(row, version)
            # Keep invalid v1 text in the durable request as before. V2 source
            # files are already immutable in this user's Git commit.
            repository = self.repository(project, workspace)
            if 'aps-project.json' not in repository.files(row['head_commit']):
                text = repository.content(row['head_commit'], 'workflow.py')
                return {'text': text, 'context': self.code_context(project, row, text)}
            try:
                from aps_app.projects.code.embedded import replace
                from aps_app.projects.code.project_source import MANIFEST, parse as parse_project, symbol
                parsed = self.projection(row)
                original_manifest = parsed.manifest
                if graph_name and graph_name != parsed.entity['name']:
                    parsed = parse_project(original_manifest, parsed.files, graph_name=graph_name)
                declared = parsed.bindings
                original = parsed.files
                inputs, library_files = {}, {}
                if parsed.manifest.get('physical_worlds'):
                    with self.database.transaction() as connection:
                        snapshot = self.projects._snapshot(project,self.projects._revision(connection,project,base_revision))
                    parsed, inputs, library_files = self._physical_updates(parsed, snapshot, original_manifest)
                if bindings and bindings not in (declared,parsed.bindings):
                    raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'bindings должны совпадать с manifest')
                entry = symbol(parsed.manifest['entrypoint'])[0]
                canonical = replace(parsed.files[entry], parsed.manifest)
                if canonical != original[entry] or parsed.files != original or parsed.manifest != original_manifest:
                    edits = {path:text for path,text in parsed.files.items() if original.get(path)!=text}
                    edits.update({entry: canonical, MANIFEST: wire(parsed.manifest)})
                    commit = repository.prepare_files(edits, base=row['head_commit'], actor=actor,
                                                      request_id=request_key, message='Изменение вычислений')
                    parsed = parse_project(parsed.manifest, {**parsed.files, entry: canonical})
                    row = {**row, 'head_commit': commit}
            except PlannerError as error:
                return {'invalid': error.code, 'code_commit': row['head_commit']}
            return {'text': parsed.text, 'context': self.code_context(project, row, parsed),
                    'source_project': {'manifest': parsed.manifest, 'files': parsed.files}, 'bindings': parsed.bindings,
                    'physical_inputs': inputs, 'library_files': library_files, 'graph_name': parsed.entity['name']}
        record, row = self._request(project, actor, workspace, request_key, payload, prepare=prepare)
        if record['response']:
            return json.loads(record['response'])
        prepared = json.loads(record['payload'])['prepared']
        if 'invalid' in prepared:
            return self._finish_once(project, actor, workspace, record, {'status': 'invalid', 'code': prepared['invalid'],
                'request_id': record['id'], 'code_commit': prepared['code_commit']})
        graph_name=prepared.get('graph_name',graph_name)
        hook = WorkspacePublication(self, project, actor, workspace, version, record, prepared['context'], graph_name)
        hook.physical_inputs = prepared.get('physical_inputs', {})
        hook.library_files = prepared.get('library_files', {})
        response = self.projects.configure(project, row['branch_id'], actor, base_revision=base_revision,
            entity={'name': graph_name}, source_text=prepared['text'], code_edit=True, bindings=prepared.get('bindings', bindings),
            source_guard=source_guard, publication=hook, source_project=prepared.get('source_project'), source_origin=row['graph_name'] or None)
        if response['status'] != 'accepted':
            return self._finish_once(project, actor, workspace, record, response, capability='read')
        return response

    def submit(self, project, actor, workspace, *, version, bindings, budget, environment, request_key, attribution=None):
        payload = {'kind': 'run', 'version': version, 'bindings': bindings, 'budget': budget, 'environment': environment}
        def prepare(row):
            self.version(row, version)
            try:
                parsed = self.projection(row, graph_name=row['graph_name'])
            except PlannerError as error:
                raise PlannerError('WORKSPACE_UNAPPLIED', 'Изменённый проект сначала нужно проверить и применить', validation_code=error.code) from error
            context = self.code_context(project, row, parsed)
            if hasattr(parsed, 'bindings') and bindings and bindings != parsed.bindings:
                raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'bindings должны совпадать с manifest')
            if context['source_hash'] != row['applied_source_hash']:
                raise PlannerError('WORKSPACE_UNAPPLIED', 'Сначала примените изменённый граф; произвольный Python требует RunScript')
            if self.projects.jobs is None:
                raise PlannerError('QUEUE_UNAVAILABLE', 'Очередь не подключена')
            return {'context': context, 'revision': row['applied_revision'], 'graph_name': row['graph_name'], 'branch': row['branch_id'],
                    'operation':pipeline_operation(self.projects.jobs.catalogue,parsed.entity['steps']),
                    'bindings': parsed.bindings if hasattr(parsed, 'bindings') else bindings}
        return self._submit(project, actor, workspace, request_key, payload, prepare, attribution)

    def _submit(self, project, actor, workspace, request_key, payload, prepare, attribution):
        record, _ = self._request(project, actor, workspace, request_key, payload, capability='run', prepare=prepare)
        if record['response']:
            return json.loads(record['response'])
        fixed = json.loads(record['payload'])['prepared']
        # Existing drafts use different subject fields for scripts and pipelines.
        script = payload['kind'] == 'run_script'
        name = fixed['name'] if script else fixed['graph_name']
        operation = 'run_script' if script else fixed.get('operation', 'run_pipeline')
        attributes = {} if script else {'bindings': fixed['bindings']}
        if payload['budget'] is not None:
            attributes['compute_budget'] = payload['budget']
        hook = WorkspacePublication(self, project, actor, workspace, payload['version'], record, fixed['context'], name)
        return self.projects.submit(project, fixed['branch'], actor, revision=fixed['revision'],
            operation=operation, object_name=name, attributes=attributes, environment=payload['environment'],
            request_key='ws:' + workspace + ':' + request_key, attribution=attribution, publication=hook)

    def job(self, project, actor, workspace, job_id, *, result=False):
        with self.database.transaction() as connection:
            self._access(connection, project, actor, workspace)
            row = connection.execute(select(workspace_runs).where(workspace_runs.c.workspace_id == workspace,
                workspace_runs.c.job_id == job_id)).first()
            if row is None:
                raise PlannerError('JOB_NOT_FOUND', 'Задание не относится к рабочей области')
        response = self.projects.read_job(project, job_id, actor, result=result)
        output = response.get('result')
        if output:
            from aps_app.scripts.spec import RESULT, reference
            if output.get('format_id') == RESULT and 'report' in output['data']['outputs']:
                report = reference(output['artifacts']['report'])
                if report.media_type == 'application/json' and report.size_bytes <= 1024**2:
                    response['analysis_report'] = json.loads(self.projects.store.read_artifact(project, report))
        return response

    def script_output(self, project, actor, workspace, job_id, name):
        from aps_app.scripts.spec import RESULT, reference
        output = self.job(project, actor, workspace, job_id, result=True).get('result') or {}
        if output.get('format_id') != RESULT or name not in output['data']['outputs']:
            raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Выберите опубликованный выход скрипта')
        ref = reference(output['artifacts'][name])
        return self.projects.store.artifact_path(project, ref), ref.media_type

    def local_inputs(self, project, actor, workspace, *, inputs, results):
        from aps_app.scripts.results import browser_inputs
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
        return browser_inputs(self.projects, project, row['base_revision'], inputs, results)

    def script_inputs(self, project, actor, workspace, *, job_id=None, offset=0, limit=20):
        from aps_app.scripts.results import page
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            _, policy = self.projects._access(connection, project, actor)
            return page(self.projects, project, connection, job_id, offset, limit, row['branch_id'],
                        actor=actor if 'run' in policy['capabilities'] else None)

    def apply_script(self, project, actor, workspace, *, version, base_revision, name, configuration, request_key):
        from aps_app.scripts.bundle import declaration
        from aps_app.scripts.results import file_selection, resolve
        from planner.domain.jobs import artifact_references
        if (not isinstance(name, str) or not name or not isinstance(base_revision, str)
                or not isinstance(configuration, dict) or set(configuration) - {'results'} != {'files', 'entrypoint', 'argv', 'environment', 'inputs',
                'outputs', 'seed', 'network', 'disk_bytes', 'log_bytes'} or configuration['network'] != 'none'):
            raise PlannerError('SCRIPT_INPUT_INVALID', 'Нужен полный явный script manifest с network=none')
        payload = {'kind': 'apply_script', 'version': version, 'base_revision': base_revision, 'name': name, 'configuration': configuration}
        def prepare(row):
            self.version(row, version)
            repository = self.repository(project, workspace)
            selected = configuration['files']
            if (not isinstance(selected, list) or not 1 <= len(selected) <= 128
                    or any(not isinstance(path, str) for path in selected) or len(set(selected)) != len(selected)):
                raise PlannerError('SCRIPT_BUNDLE_INVALID', 'Укажите явный список файлов программы')
            files = {path: repository.content(row['head_commit'], path) for path in selected}
            inputs, results = resolve(self.projects, project, configuration.get('results', {}), configuration['inputs'], base_revision)
            entity = declaration(self.projects.store, project, name=name, files=files, inputs=inputs,
                **{key: value for key, value in configuration.items() if key not in {'network', 'files', 'inputs', 'results'}})
            context = {'workspace_id': workspace, 'code_commit': row['head_commit'], 'kind': 'script-bundle',
                'source_ref': entity.data['code_ref'], 'source_hash': entity.data['code_ref']['sha256'], 'path': configuration['entrypoint']}
            entity.provenance = {'workspace': context}
            if results:
                entity.provenance['results'] = results
            return {'entity': entity.to_dict(), 'context': context}
        record, row = self._request(project, actor, workspace, request_key, payload, prepare=prepare)
        if record['response']:
            return json.loads(record['response'])
        prepared = json.loads(record['payload'])['prepared']
        try:
            with self.database.transaction() as connection:
                self._access(connection, project, actor, workspace, capability='edit')
                revision = self.projects._revision(connection, project, base_revision)
                snapshot = self.projects._snapshot(project, revision)
                allowed = {digest(ref.to_dict()) for ref in artifact_references(snapshot.to_dict())}
            if any(digest(ref) not in allowed for ref in configuration['inputs'].values() if not file_selection(ref)):
                raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Вход должен принадлежать разрешённой исходной ревизии')
            from planner.domain import DataProduct
            entity = DataProduct.from_dict(prepared['entity'])
            with MissionPlanner(snapshot, plugins=self.projects.plugins, artifact_store=self.projects.store) as planner:
                planner.validate_request('run_script', entity, {})
        except PlannerError as error:
            return self._finish_once(project, actor, workspace, record,
                {'status': 'invalid', 'code': error.code, 'request_id': record['id']})
        hook = WorkspacePublication(self, project, actor, workspace, version, record, prepared['context'], name,
                                    script_files=prepared['entity']['artifacts'])
        response = self.projects.configure(project, row['branch_id'], actor, base_revision=base_revision,
            entity=prepared['entity'], publication=hook)
        if response['status'] != 'accepted':
            return self._finish_once(project, actor, workspace, record, response)
        return response

    def submit_script(self, project, actor, workspace, *, version, script_request, budget, environment, request_key, attribution=None):
        payload = {'kind': 'run_script', 'version': version, 'script_request': script_request, 'budget': budget, 'environment': environment}
        def prepare(row):
            self.version(row, version)
            with self.database.transaction() as connection:
                applied = connection.execute(select(workspace_requests).where(workspace_requests.c.id == script_request,
                    workspace_requests.c.workspace_id == workspace, workspace_requests.c.user_id == actor)).mappings().first()
            if applied is None or applied['status'] != 'accepted':
                raise PlannerError('WORKSPACE_UNAPPLIED', 'Сначала примените программу')
            saved = json.loads(applied['payload'])
            if saved['client']['kind'] != 'apply_script':
                raise PlannerError('WORKSPACE_UNAPPLIED', 'Нужна принятая программа')
            repository = self.repository(project, workspace)
            code = saved['prepared']['entity']['artifacts']
            if any(source_hash(repository.content(row['head_commit'], path.removeprefix('code/'))) != ref['sha256'] for path, ref in code.items()):
                raise PlannerError('WORKSPACE_UNAPPLIED', 'Файлы изменились после применения программы')
            response = json.loads(applied['response'])
            return {'context': saved['prepared']['context'], 'revision': response['revision'],
                'name': saved['prepared']['entity']['name'], 'branch': row['branch_id']}
        return self._submit(project, actor, workspace, request_key, payload, prepare, attribution)

    def runs(self, project, actor, workspace):
        with self.database.transaction() as connection:
            self._access(connection, project, actor, workspace)
            rows = connection.execute(select(jobs.c.id, jobs.c.status, jobs.c.created_at, jobs.c.operation, jobs.c.object_name, workspace_runs.c.code_commit)
                .join(workspace_runs, workspace_runs.c.job_id == jobs.c.id)
                .where(workspace_runs.c.workspace_id == workspace, jobs.c.status != 'DELETED')
                .order_by(jobs.c.created_at.desc()).limit(50)).mappings().all()
            return {'jobs': [dict(row) for row in rows]}

    def export(self, project, actor, workspace):
        with self.database.transaction() as connection:
            row = self._access(connection, project, actor, workspace)
            repository = self.repository(project, workspace)
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for path in repository.files(row['head_commit']):
                    archive.writestr(path, repository.content(row['head_commit'], path))
                archive.writestr('.aps/workspace.json', wire({key: row[key] for key in
                    ('id', 'project_id', 'branch_id', 'base_revision', 'head_commit', 'version', 'graph_name')}))
            return buffer.getvalue()


class WorkspacePublication:
    """Trusted transaction hook; HTTP payloads cannot supply this object."""
    def __init__(self, service, project, actor, workspace, version, record, context, graph_name, *, script_files=None):
        self.script_files = script_files
        self.service, self.project, self.actor = service, project, actor
        self.workspace, self.version, self.record, self.context, self.graph_name = workspace, version, record, context, graph_name

    def check(self, connection, *, capability='edit'):
        row = self.service._access(connection, self.project, self.actor, self.workspace, capability=capability)
        self.service.version(row, self.version)

    def existing(self, connection):
        self.service._access(connection, self.project, self.actor, self.workspace, capability='edit')
        return self.service._saved_response(connection, self.record)

    def accepted(self, connection, revision, draft_id):
        extra = {'workspace_version': self.version + 1}
        changes = {'base_revision': revision, 'version': self.version + 1, 'updated_at': time.time()}
        if self.script_files is None:
            changes.update(applied_revision=revision, applied_source_hash=self.context['source_hash'],
                           head_commit=self.context['code_commit'], graph_name=self.graph_name)
        else:
            extra.update(script_request=self.record['id'], definition_name=self.graph_name,
                         code_files={path.removeprefix('code/'): ref['sha256'] for path, ref in self.script_files.items()})
        branch = connection.execute(update(workspaces).where(workspaces.c.id == self.workspace)
            .values(**changes).returning(workspaces.c.branch_id)).scalar_one()
        self.service._finish(connection, self.record, {'status': 'accepted', 'project_id': self.project,
            'revision': revision, 'branch_id': branch, 'draft_id': draft_id, **extra})
        return extra

    def submitted(self, connection, job_id, revision):
        response = {'status': 'submitted', 'job_id': job_id, 'revision': revision, 'reused': False}
        connection.execute(insert(workspace_runs).values(job_id=job_id, workspace_id=self.workspace,
            code_commit=self.context['code_commit'], source_ref=wire(self.context['source_ref'])))
        self.service._finish(connection, self.record, response)
        return response

    def reused(self, connection, submission):
        known = connection.execute(select(workspace_runs).where(workspace_runs.c.job_id == submission['job_id'],
            workspace_runs.c.workspace_id == self.workspace)).mappings().first()
        if known is None or known['code_commit'] != self.context['code_commit']:
            raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другому контексту кода')
        response = {'status': 'submitted', 'job_id': submission['job_id'], 'revision': submission['revision'], 'reused': True}
        return self.service._finish(connection, self.record, response)
