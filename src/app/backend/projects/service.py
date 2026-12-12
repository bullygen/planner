"""Immutable MSB revisions and transactional service metadata.

CAS publication precedes the SQL commit. A crash can leave an unreachable blob,
never a visible partial revision. Forks share the same immutable snapshot and CAS
namespace; membership is checked again on every read. No numerical code runs here.
"""

import base64
import json
import os
import re
import stat
import threading
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, insert, select, update

from aps_app.code.physical_sources import preserve_json_numbers
from aps_app.db.schema import (
    accounts,
    auth_tokens,
    branches,
    drafts,
    events,
    job_commands,
    members,
    projects,
    project_forks,
    revisions,
    submissions,
)
from aps_app.projects.access import ROLES, changed_paths, contains, encode, policy, project_view, require, require_run_permissions
from aps_app.projects.events import append_event, deliver_job_events, public_event
from aps_app.projects.history import ProjectHistory
from aps_app.projects.forks import ProjectForks
from aps_app.projects.sharing import ProjectSharing
from aps_app.projects.reviews import ProjectReviews, _ancestors
from planner import MissionPlanner
from planner.workflow import PIPELINE_OPERATIONS, request_operations
from planner.domain import DataProduct, ArtifactRef, MissionProject
from planner.storage.model_inputs import model_files
from planner.errors import PlannerError
from planner.domain.content import digest, json_bytes

MANAGED_PREFIX = 'aps_'


def wire(value):
    return json_bytes(value).decode()



class ProjectService(ProjectHistory, ProjectSharing, ProjectForks, ProjectReviews):
    def __init__(self, database, store, *, plugins=None, jobs=None, default_environment=None):
        self.database, self.store, self.plugins, self.jobs = database, store, plugins, jobs
        self.default_environment = default_environment
        self._published_lock = threading.Lock()
        self._published_view = None
        if jobs is not None and jobs.queue.database is not database:
            raise ValueError('Project metadata and queue must use the same Database')

    def _access(self, connection, project_id, actor, *, lock=False):
        query = select(projects).where(projects.c.id == project_id)
        if lock and self.database.dialect == 'postgresql':
            query = query.with_for_update()
        project = connection.execute(query).mappings().first()
        membership = connection.execute(select(members.c.policy).where(
            members.c.project_id == project_id, members.c.user_id == actor)).scalar_one_or_none()
        if project is None or not project['ready'] or membership is None:
            # The same response for an absent project and a non-member.
            raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
        return project, json.loads(membership)

    @staticmethod
    def _branch(connection, project_id, branch_id):
        row = connection.execute(select(branches).where(
            branches.c.project_id == project_id, branches.c.id == branch_id)).mappings().first()
        if row is None:
            raise PlannerError('BRANCH_NOT_FOUND', 'Ветвь не найдена')
        return row

    @staticmethod
    def _revision(connection, project_id, revision_id):
        row = connection.execute(select(revisions).where(
            revisions.c.project_id == project_id, revisions.c.id == revision_id)).mappings().first()
        if row is None:
            raise PlannerError('REVISION_NOT_FOUND', 'Ревизия не найдена')
        return row

    def _snapshot(self, project_id, row):
        reference = ArtifactRef.from_dict(json.loads(row['snapshot_ref']))
        value = json.loads(self.store.read_artifact(project_id, reference))
        result = MissionProject.from_dict(value)
        if result.fingerprint() != row['fingerprint'] or result.name != project_id:
            raise PlannerError('REVISION_INTEGRITY', 'Не совпала идентичность сохранённой ревизии')
        return result

    @staticmethod
    def _active_workflow(connection, row, document):
        items = document['items']
        paths = {encode(('items', name)): name for name, item in items.items()
                 if item.get('type') == 'PipelineDefinition'}
        if len(paths) < 2:
            return next(iter(paths.values()), None)
        # Older projects can carry several named declarations. Resolve the
        # latest accepted scheme on this revision's own ancestry.
        project = row['project_id']
        chain = _ancestors(project, row['id'], 'workflow_ancestors')
        ref = connection.execute(select(events.c.entity_ref).join_from(chain, events, events.c.revision == chain.c.id)
            .where(events.c.project_id == project, events.c.kind == 'graph.changed', events.c.entity_ref.in_(paths))
            .order_by(chain.c.depth, events.c.cursor.desc()).limit(1)).scalar_one_or_none()
        if ref is not None:
            return paths[ref]
        original = items.get('metadata', {}).get('provenance', {}).get('scenario_graph')
        return original if original in paths.values() else min(paths.values())

    def _revision_inputs(self, project_id, row):
        raw = row['model_inputs_ref']
        if raw is None:
            return None
        ref = ArtifactRef.from_dict(json.loads(raw))
        return json.loads(self.store.read_artifact(project_id, ref))

    def _input_preview(self, project_id, row, access, document):
        if '' not in access['read_paths']:
            return {}
        inputs = self._revision_inputs(project_id, row)
        if inputs is None:
            inputs = model_files(document)
        if 'soap' not in inputs:
            return {}
        return {'soap_tables': [{'name': name, 'size_bytes': ref['size_bytes']}
                                for name, ref in sorted(inputs['soap'].items())]}

    def _publish(self, connection, project, actor, *, parent_id=None, journal_ref=None, source_document=None,
                 prepared_documents=None, source_documents=(), model_inputs=None):
        document = project.to_dict()
        if model_inputs is None:
            model_inputs = model_files(document, store=self.store)
        model_ref = (self.store.put_artifact(project.name, json_bytes(model_inputs), role='revision-model-inputs')
                     if model_inputs else None)
        reference = self.store.put_artifact(project.name, json_bytes(document), role='experiment-revision')
        parent = self._revision(connection, project.name, parent_id) if parent_id else None
        source_refs = json.loads(parent['source_refs']) if parent is not None else {}
        prepared_refs = json.loads(parent['prepared_refs']) if parent is not None else {}
        for document in ([source_document] if source_document is not None else []) + list(source_documents):
            source_ref = self.store.put_artifact(project.name, json_bytes(document), role='workflow-source')
            source_refs[document['entity']['name']] = source_ref.to_dict()
        for name, document in (prepared_documents or {}).items():
            prepared_refs[name] = self.store.put_artifact(project.name, json_bytes(document), role='prepared-input-source').to_dict()
        revision_id = uuid.uuid4().hex
        connection.execute(insert(revisions).values(project_id=project.name, id=revision_id,
            parent_id=parent_id, author=actor, snapshot_ref=wire(reference.to_dict()),
            journal_ref=wire(journal_ref.to_dict()) if journal_ref else None,
            source_refs=wire(source_refs),
            prepared_refs=wire(prepared_refs), model_inputs_ref=wire(model_ref.to_dict()) if model_ref else None,
            fingerprint=project.fingerprint(), created_at=datetime.now(UTC).isoformat()))
        return revision_id

    @staticmethod
    def _event(connection, project_id, kind, branch_id=None, revision=None):
        # All mutations hold the project row lock (BEGIN IMMEDIATE on SQLite).
        # A per-project counter has commit order, unlike a PostgreSQL sequence.
        return append_event(connection, project_id, kind, branch_id, revision)

    def create(self, actor, *, title='Научный эксперимент', scenario=None):
        source = None
        if scenario is not None:
            from aps_app.projects.scenarios import SCENARIOS, input_files, load, populate
            if not isinstance(scenario, str) or scenario not in SCENARIOS:
                raise PlannerError('INPUT_INVALID', 'Выберите сценарий S01–S09')
            label, snapshot, source = load(scenario)
            inputs = input_files(self.store.root, snapshot)
            title = scenario + '. ' + label
        if not isinstance(title, str) or not 1 <= len(title) <= 256:
            raise PlannerError('INPUT_INVALID', 'Название должно содержать от 1 до 256 символов')
        project_id = MANAGED_PREFIX + uuid.uuid4().hex
        with self.database.transaction(write=True) as connection:
            # Reserve access control before creating any files. A crash leaves
            # a hidden, denied reservation; old endpoints cannot expose it.
            connection.execute(insert(projects).values(id=project_id, title=title, title_folded=title.casefold(), owner=actor, event_cursor=0, ready=0))
            connection.execute(insert(members).values(project_id=project_id, user_id=actor, policy=wire(policy('owner'))))
        project = self.store.create(project_id, title)
        if source is not None:
            populate(self.store, project, snapshot, source, inputs)
            from aps_app.code.physical_sources import canonical_program
            source = canonical_program(source,lambda name:project.get_item(name).to_dict())
            project.get_item('metadata').provenance.update(scenario=scenario,
                scenario_world=source['bindings']['world'], scenario_graph=source['entity']['name'])
            self.store.save(project_id, project)
        with self.store.lock(project_id), self.database.transaction(write=True) as connection:
            revision_id = self._publish(connection, project, actor, source_document=source)
            connection.execute(insert(branches).values(project_id=project_id, id='main',
                head_revision=revision_id, owner=actor, protected=1))
            self._event(connection, project_id, 'project.created', 'main', revision_id)
            if source is not None:
                from aps_app.db.schema import project_inputs
                for path, ref in inputs:
                    connection.execute(insert(project_inputs).values(project_id=project_id, sha256=ref.sha256,
                        filename=path.name, reference=wire(ref.to_dict()), created_by=actor))
                connection.execute(insert(branches).values(project_id=project_id, id='work',
                    head_revision=revision_id, owner=actor, protected=0, base_revision=revision_id))
            connection.execute(update(projects).where(projects.c.id == project_id).values(ready=1))
        if source is not None:
            return {'project_id': project_id, 'branch_id': 'work', 'revision': revision_id,
                    'graph': source['entity']['name'], 'world': source['bindings']['world']}
        return {'project_id': project_id, 'branch_id': 'main', 'revision': revision_id}

    def is_managed(self, project_id):
        with self.database.transaction() as connection:
            return connection.execute(select(projects.c.id).where(projects.c.id == project_id)).first() is not None

    def require_owner(self, project_id, actor):
        with self.database.transaction() as connection:
            project, access = self._access(connection, project_id, actor)
            require(access, 'members')
            if project['owner'] != actor:
                raise PlannerError('PROJECT_FORBIDDEN', 'Только владелец назначает права участников')

    def list(self, actor, *, limit=100, offset=0, search='', group='all'):
        self._page(limit, offset)
        if group not in ('all', 'own', 'invited'):
            raise PlannerError('INPUT_INVALID', 'Неизвестная группа проектов')
        with self.database.transaction() as connection:
            query = select(projects.c.id, projects.c.title, (projects.c.owner == actor).label('is_owner'),
                project_forks.c.source.label('source_project'), project_forks.c.source_revision, members.c.policy).join_from(
                projects, members, projects.c.id == members.c.project_id).outerjoin(project_forks, project_forks.c.target == projects.c.id).where(
                members.c.user_id == actor, projects.c.ready == 1)
            if group != 'all':
                query = query.where(projects.c.owner == actor if group == 'own' else projects.c.owner != actor)
            rows = connection.execute(self.search_projects(query, search).order_by(projects.c.id).limit(limit).offset(offset)).mappings()
            result = []
            for row in rows:
                item = dict(row)
                item['can_read_inputs'] = '' in json.loads(item.pop('policy'))['read_paths']
                result.append(item)
            return result

    def read(self, project_id, branch_id, actor, *, revision=None):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read')
            branch = self._branch(connection, project_id, branch_id)
            row = self._revision(connection, project_id, revision or branch['head_revision'])
            project = self._snapshot(project_id, row)
            document = project.to_dict()
            workflow = self._active_workflow(connection, row, document)
            if workflow is not None and not contains(access['read_paths'], encode(('items', workflow))):
                workflow = None
            return {**self._input_preview(project_id, row, access, document),
                    'project_id': project_id, 'branch_id': branch_id, 'revision': row['id'],
                    'head_revision': branch['head_revision'], 'protected': bool(branch['protected']),
                    'is_branch_owner': branch['owner'] == actor,
                    'active_workflow': workflow,
                    'project': project_view(document, access['read_paths']), 'access': access}

    def membership_page(self, project_id, actor, *, candidates=False, search='', offset=0, limit=30):
        self._page(limit, offset)
        if len(search) > 128:
            raise PlannerError('INPUT_INVALID', 'Слишком длинное имя для поиска')
        with self.database.transaction() as connection:
            project, own = self._access(connection, project_id, actor)
            require(own, 'members')
            if project['owner'] != actor:
                raise PlannerError('PROJECT_FORBIDDEN', 'Список доступен владельцу проекта')
            # Number before filtering so a person keeps the same label in search and on the roster.
            directory = select(accounts.c.id, accounts.c.username, accounts.c.active, accounts.c.deleted,
                func.row_number().over(order_by=(accounts.c.created, accounts.c.id)).label('account_number')).subquery()
            if candidates:
                query = select(directory.c.id, directory.c.username, directory.c.account_number).where(
                    directory.c.active == 1, directory.c.deleted == 0,
                    ~directory.c.id.in_(select(members.c.user_id).where(members.c.project_id == project_id)),
                    directory.c.username.icontains(search, autoescape=True)).order_by(directory.c.username)
            else:
                query = select(members.c.user_id.label('id'), directory.c.username, directory.c.account_number, members.c.policy
                    ).outerjoin(directory, directory.c.id == members.c.user_id).where(members.c.project_id == project_id
                    ).order_by(members.c.user_id)
            rows = connection.execute(query.offset(offset).limit(limit + 1)).mappings().all()
            users = [dict(row) for row in rows[:limit]]
            for row in users:
                if 'policy' in row:
                    row['policy'] = json.loads(row['policy'])
                    row['etag'] = digest(row['policy'])
            return {'users': users, 'next_offset': offset + limit if len(rows) > limit else None,
                    'roles': {name: sorted(rights) for name, rights in ROLES.items() if name != 'owner'}}

    @staticmethod
    def _check_member_version(connection, project_id, user_id, expected):
        if expected is None:
            return
        value = connection.execute(select(members.c.policy).where(members.c.project_id == project_id,
            members.c.user_id == user_id)).scalar_one_or_none()
        current = '"' + digest(json.loads(value)) + '"' if value is not None else 'absent'
        if expected != current:
            raise PlannerError('MEMBERSHIP_CONFLICT', 'Права участника изменились. Перечитайте список.')

    def set_member(self, project_id, actor, user_id, *, role='reader', read_paths=('',),
                   write_paths=('',), capabilities=None, expected=None):
        if not isinstance(user_id, str) or not re.fullmatch(r'(?:u:[a-f0-9]{32}|[A-Za-z0-9_.-]{1,64})', user_id):
            raise PlannerError('USER_INVALID', 'Некорректный идентификатор пользователя')
        access = policy(role, read_paths, write_paths, capabilities)
        with self.database.transaction(write=True) as connection:
            project, own = self._access(connection, project_id, actor, lock=True)
            require(own, 'members')
            if project['owner'] != actor or user_id == project['owner'] or role == 'owner':
                raise PlannerError('PROJECT_FORBIDDEN', 'Только владелец назначает права участников')
            self._check_member_version(connection, project_id, user_id, expected)
            connection.execute(delete(members).where(members.c.project_id == project_id, members.c.user_id == user_id))
            connection.execute(update(auth_tokens).where(auth_tokens.c.project_id == project_id,
                auth_tokens.c.account_id == user_id).values(revoked=1))
            connection.execute(insert(members).values(project_id=project_id, user_id=user_id, policy=wire(access)))
            self._event(connection, project_id, 'access.changed')

    def remove_member(self, project_id, actor, user_id, *, expected=None):
        with self.database.transaction(write=True) as connection:
            project, _ = self._access(connection, project_id, actor, lock=True)
            if project['owner'] != actor or user_id == actor:
                raise PlannerError('PROJECT_FORBIDDEN', 'Нельзя отозвать владельца проекта')
            self._check_member_version(connection, project_id, user_id, expected)
            connection.execute(delete(members).where(members.c.project_id == project_id, members.c.user_id == user_id))
            connection.execute(update(auth_tokens).where(auth_tokens.c.project_id == project_id,
                auth_tokens.c.account_id == user_id).values(revoked=1))
            self._event(connection, project_id, 'access.changed')

    def fork(self, project_id, revision_id, branch_id, actor, *, request_key=None):
        if not isinstance(branch_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', branch_id):
            raise PlannerError('BRANCH_INVALID', 'Некорректное имя ветви')
        if request_key is not None and (not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('INPUT_INVALID', 'Некорректный Idempotency-Key ветви')
        with self.database.transaction(write=True) as connection:
            _, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'fork')
            previous = connection.execute(select(branches).where(branches.c.project_id == project_id,
                branches.c.owner == actor, branches.c.request_key == request_key)).mappings().first() if request_key is not None else None
            if previous:
                if previous['id'] != branch_id or previous['base_revision'] != revision_id:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другой ветви')
                return {'project_id': project_id, 'branch_id': branch_id, 'revision': revision_id}
            self._revision(connection, project_id, revision_id)
            if connection.execute(select(branches.c.id).where(
                    branches.c.project_id == project_id, branches.c.id == branch_id)).first():
                raise PlannerError('BRANCH_EXISTS', 'Ветвь уже существует')
            connection.execute(insert(branches).values(project_id=project_id, id=branch_id,
                head_revision=revision_id, owner=actor, protected=0, base_revision=revision_id, request_key=request_key))
            self._event(connection, project_id, 'branch.created', branch_id, revision_id)
        return {'project_id': project_id, 'branch_id': branch_id, 'revision': revision_id}

    def configure(self, project_id, branch_id, actor, *, base_revision, entity, source_text=None,
                  code_edit=False, source_origin=None, bindings=None, source_guard=None, publication=None, request_key=None,
                  source_project=None, full_source_read=False, json_origin=None, library_profile=None):
        """Keep the submitted draft, then invoke the existing MSB configure operation.

        Graph/code projection uses the same publication boundary and MSB journal.
        Source is a sidecar; it does not change physical object fingerprints.
        """
        if (not isinstance(base_revision, str) or not isinstance(entity, dict)
                or not isinstance(entity.get('name'), str)
                or source_text is not None and not isinstance(source_text, str)
                or source_origin is not None and not isinstance(source_origin, str)):
            raise PlannerError('INPUT_INVALID', 'Нужны base_revision и именованная конфигурация')
        if source_project is not None and (not code_edit or publication is None or not isinstance(source_project, dict)
                or set(source_project) != {'manifest', 'files'}):
            raise PlannerError('INPUT_INVALID', 'Полный исходник принимается только из личной рабочей области')
        if json_origin is not None and (not isinstance(json_origin,str) or not json_origin or code_edit
                                        or entity.get('type')=='PipelineDefinition'):
            raise PlannerError('INPUT_INVALID','Укажите исходную конфигурацию для JSON-правки')
        payload = wire({'entity': entity, 'source_text': source_text,
                        **({'code_edit': True} if code_edit else {}), **({'bindings': bindings} if bindings is not None or code_edit else {}),
                        **({'source_origin': source_origin} if source_origin else {}),
                        **({'json_origin': json_origin} if json_origin is not None else {}),
                        **({'library_profile': library_profile} if library_profile is not None else {}),
                        **({'source_project': source_project} if source_project is not None else {})})
        if len(payload.encode()) > 4 * 1024**2:
            raise PlannerError('REQUEST_TOO_LARGE', 'Черновик превышает 4 MiB')
        if request_key is not None and (publication is not None or not isinstance(request_key, str)
                or not re.fullmatch('[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('INPUT_INVALID', 'Нужен отдельный Idempotency-Key конфигурации')
        request_hash = digest({'branch_id': branch_id, 'base_revision': base_revision, 'payload': payload})
        draft_id = uuid.uuid4().hex
        path = encode(('items', entity['name']))
        def finish(connection, result):
            if request_key is not None:
                connection.execute(update(drafts).where(drafts.c.id == draft_id).values(response=wire(result)))
            return result
        with self.database.transaction(write=True) as connection:
            _, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'edit', path=path)
            if full_source_read or code_edit or entity.get('type') == 'ScheduleCandidate':
                require(access, 'read', path='')
            if source_origin:
                require(access, 'read', path=encode(('items', source_origin)))
            self._branch(connection, project_id, branch_id)
            previous = connection.execute(select(drafts).where(drafts.c.project_id == project_id,
                drafts.c.user_id == actor, drafts.c.request_key == request_key)).mappings().first() if request_key is not None else None
            if previous:
                if previous['request_hash'] != request_hash:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другой конфигурации')
                if previous['response']:
                    return json.loads(previous['response'])
                draft_id = previous['id']
            else:
                connection.execute(insert(drafts).values(id=draft_id, project_id=project_id,
                    branch_id=branch_id, user_id=actor, base_revision=base_revision,
                    payload=payload, status='pending', error_code=None,
                    request_key=request_key, request_hash=request_hash if request_key else None))
        # Match the worker's publication order: filesystem project lock, then SQL.
        with self.store.lock(project_id), self.database.transaction(write=True) as connection:
            _, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'edit', path=path)
            if full_source_read or code_edit or entity.get('type') == 'ScheduleCandidate':
                require(access, 'read', path='')
            if request_key is not None:
                previous = connection.execute(select(drafts.c.response).where(drafts.c.id == draft_id)).scalar_one()
                if previous:
                    return json.loads(previous)
            branch = self._branch(connection, project_id, branch_id)
            if publication is not None:
                existing = publication.existing(connection)
                if existing is not None:
                    connection.execute(update(drafts).where(drafts.c.id == draft_id).values(status='superseded'))
                    return existing
                try:
                    publication.check(connection)
                except PlannerError as error:
                    connection.execute(update(drafts).where(drafts.c.id == draft_id).values(status='conflict', error_code=error.code))
                    return {'status': 'conflict', 'code': error.code, 'draft_id': draft_id,
                            'base_revision': base_revision, 'current_revision': branch['head_revision']}
            failure = None
            if branch['protected'] or branch['owner'] != actor:
                failure = '0167_BRANCH_PROTECTED'
            elif base_revision != branch['head_revision']:
                failure = '1061_REVISION_CONFLICT'
            if failure is not None:
                connection.execute(update(drafts).where(drafts.c.id == draft_id).values(
                    status='conflict' if failure == '1061_REVISION_CONFLICT' else 'rejected', error_code=failure))
                return finish(connection, {'status': 'conflict' if failure == '1061_REVISION_CONFLICT' else 'rejected',
                        'code': failure, 'draft_id': draft_id, 'base_revision': base_revision,
                        'current_revision': branch['head_revision']})
            row = self._revision(connection, project_id, base_revision)
            project = self._snapshot(project_id, row)
            before = project.to_dict()
            source_document = None
            try:
                library_files = {}
                original_input = None
                if library_profile is not None:
                    from aps_app.projects.authoring_library import profile_inputs
                    original_input, library_files = profile_inputs(library_profile,entity)
                    entity = preserve_json_numbers(original_input, entity)
                physical = getattr(publication, 'physical_inputs', {})
                if physical:
                    from aps_app.code.physical_sources import configure_inputs
                    for name in physical:
                        require(access, 'edit', path=encode(('items',name)))
                    journal = self.store.project_path(project_id) / 'runs' / ('revision-' + draft_id) / 'journal.json'
                    with MissionPlanner(project, plugins=self.plugins, artifact_store=self.store, journal_path=journal) as author:
                        configure_inputs(author, physical)
                if json_origin is not None:
                    require(access, 'read', path=encode(('items',json_origin)))
                    origin = before.get('items',{}).get(json_origin)
                    if origin is None or origin.get('type')!=entity.get('type'):
                        raise PlannerError('CONFIG_SOURCE_INVALID','Исходная версия должна иметь тот же тип в выбранной ревизии')
                    entity = preserve_json_numbers(origin,entity)
                    original_input = origin
                if original_input is not None and entity.get('type') == 'ExperimentIntent':
                    from planner.world_source import apply_screen_dimensions
                    entity = apply_screen_dimensions(original_input, entity)
                old_world = before.get('items', {}).get(json_origin) if json_origin else None
                if entity.get('format_id')=='experiment-system-1.0' and (old_world or library_profile is not None):
                    from aps_app.code.physical_sources import align_board_models, configure_inputs
                    def model_input(name):
                        require(access, 'read', path=encode(('items',name)))
                        return before['items'][name]
                    entity, native_inputs = align_board_models(old_world,entity,project,model_input)
                    if native_inputs:
                        for name in native_inputs:
                            require(access, 'edit', path=encode(('items',name)))
                        with MissionPlanner(project, plugins=self.plugins, artifact_store=self.store) as author:
                            configure_inputs(author,native_inputs)

                if code_edit:
                    if source_project is None:
                        from aps_app.code.managed import parse
                        parsed = parse(source_text)
                    else:
                        from aps_app.code.project_source import parse
                        from aps_app.code.embedded import check
                        check(source_project['manifest'], source_project['files'])
                        parsed = parse(source_project['manifest'], source_project['files'], graph_name=entity['name'])
                        if parsed.text != source_text or bindings != parsed.bindings:
                            raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Исходник и inputs должны совпадать с manifest')
                    if parsed.entity['name'] != entity['name']:
                        raise PlannerError('SOURCE_NAME_MISMATCH', 'Имя декларации должно совпадать с выбранным именем графа')
                    entity = parsed.entity
                    if any(not isinstance(step, dict) or 'obj' not in step for step in entity['steps'].values()):
                        raise PlannerError('SOURCE_EXPLICIT_REFERENCE', 'У каждого шага нужен явный obj: ссылка либо None')
                    if source_guard is not None:
                        source_guard(entity)
                    source_document = parsed.document()
                elif entity.get('type') == 'PipelineDefinition':
                    origin = source_origin or (entity['name'] if entity['name'] in before.get('items', {}) else None)
                    source_document = self._graph_source(connection, project_id, row, project, access, origin, entity, bindings)
                if source_document is not None and self._active_workflow(connection, row, before) not in (None, entity['name']):
                    raise PlannerError('SOURCE_NAME_MISMATCH', 'Сохраните вычисления под именем принятой схемы ветви')
                if bindings is not None:
                    if (source_document is None or not isinstance(bindings, dict)
                            or any(not isinstance(k,str) or not k or not isinstance(v,str) or not v for k,v in bindings.items())):
                        raise PlannerError('SOURCE_BINDINGS_INVALID', 'Для привязок нужен граф и именованные входы')
                    for target in bindings.values():
                        require(access, 'read', path=encode(('items', target)))
                        if project.get_item(target) is None:
                            raise PlannerError('SOURCE_BINDINGS_INVALID', 'Вход отсутствует в выбранной ревизии')
                    if source_document.get('format_id') == 'aps-project-source-2.0' and source_document.get('bindings') != bindings:
                        raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Входы не совпадают с манифестом исходного проекта')
                    source_document['bindings'] = dict(bindings)
                if source_document and source_document['format_id'] == 'aps-project-source-2.0':
                    from aps_app.projects.bound_inputs import verify_bound_inputs
                    verify_bound_inputs(self, project_id, row, project, source_document['manifest'],
                                        source_document['files'], source_document['bindings'], connection=connection)
                if source_document is not None:
                    origin = source_origin or (entity['name'] if entity['name'] in before.get('items', {}) else None)
                    if origin:
                        from aps_app.code.storage import read_source, source_identity
                        parent = read_source(self, project_id, row, project, access, origin, connection=connection)
                        if source_document.get('format_id') == 'aps-workflow-source-1.0':
                            from aps_app.code.storage import pinned_bindings
                            ref = json.loads(row['source_refs']).get(origin)
                            if ref:
                                prior = json.loads(self.store.read_artifact(project_id, ArtifactRef.from_dict(ref)))
                                old = pinned_bindings(connection, project_id, row, origin, ref, prior)
                                if bindings is None:
                                    source_document['bindings'] = old
                                else:
                                    hidden = {k:v for k,v in old.items() if not contains(access['read_paths'], encode(('items',v)))}
                                    if hidden.keys() & bindings.keys():
                                        raise PlannerError('PROJECT_FORBIDDEN', 'Привязка относится к недоступной части конфигурации')
                                    source_document['bindings'] = hidden | bindings
                        source_document['source_parent'] = {'revision': base_revision, 'object_name': origin, 'identity': source_identity(parent)}
            except PlannerError as error:
                connection.execute(update(drafts).where(drafts.c.id == draft_id).values(status='invalid', error_code=error.code))
                return finish(connection, {'status': 'invalid', 'code': error.code, 'draft_id': draft_id})
            journal_path = self.store.project_path(project_id) / 'runs' / ('revision-' + draft_id) / 'journal.json'
            revised_workflow = (entity['name'] if source_document is not None
                                and before['items'].get(entity['name'], {}).get('type') == 'PipelineDefinition' else None)
            planner = MissionPlanner(project, plugins=self.plugins, artifact_store=self.store, journal_path=journal_path)
            try:
                if code_edit:
                    from planner.domain import PipelineDefinition
                    from planner.workflow import validate_pipeline
                    try:
                        validate_pipeline(planner, PipelineDefinition.from_dict(entity), bindings=bindings, execution_kind='trainer')
                    except PlannerError as error:
                        connection.execute(update(drafts).where(drafts.c.id == draft_id).values(status='invalid', error_code=error.code))
                        return finish(connection, {'status': 'invalid', 'code': error.code, 'draft_id': draft_id})
                response = planner.configure(project, entity=entity, raise_on_error=False,
                                             **({'workflow_revision': True} if revised_workflow else {}))
            finally:
                planner.close()
            if not response.ok:
                connection.execute(update(drafts).where(drafts.c.id == draft_id).values(
                    status='invalid', error_code='0218_CONFIGURATION_INVALID'))
                return finish(connection, {'status': 'invalid', 'code': '0218_CONFIGURATION_INVALID', 'draft_id': draft_id})
            from planner.domain.publications import validate_publications
            validate_publications(project, previous=before, revised_workflow=revised_workflow)
            for changed in changed_paths(before, project.to_dict()):
                # MSB's checked publication ledger is service metadata. The
                # caller edits the new entity, never this generated index.
                index_path = '/items/metadata/provenance/published_versions'
                if changed == index_path or changed.startswith(index_path + '/'):
                    continue
                require(access, 'edit', path=changed)
            if library_files:
                from aps_app.projects.authoring_library import pin_profile_files
                pin_profile_files(self,connection,project_id,actor,access,library_files)
            journal_ref = self.store.put_artifact_file(project_id, journal_path, role='revision-journal')
            if publication is not None and source_document is not None:
                source_document['workspace'] = publication.context
            revision_id = self._publish(connection, project, actor, parent_id=base_revision, journal_ref=journal_ref,
                                        source_document=source_document)
            published = publication.accepted(connection, revision_id, draft_id) if publication is not None else {}
            connection.execute(update(branches).where(branches.c.project_id == project_id,
                branches.c.id == branch_id).values(head_revision=revision_id))
            connection.execute(update(drafts).where(drafts.c.id == draft_id).values(status='accepted'))
            self._event(connection, project_id, 'revision.changed', branch_id, revision_id)
            if source_document:
                append_event(connection, project_id, 'graph.changed', branch_id, revision_id,
                    entity_ref=path, payload={'source_hash': source_document['source_hash'],
                        **({'previous_graph': origin} if origin else {})})
            return finish(connection, {'status': 'accepted', 'project_id': project_id, 'branch_id': branch_id,
                    'revision': revision_id, 'draft_id': draft_id, **published})

    def read_bindings(self, project_id, branch_id, actor, *, object_name, revision=None):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path=encode(('items', object_name)))
            branch = self._branch(connection, project_id, branch_id)
            row = self._revision(connection, project_id, revision or branch['head_revision'])
            raw = json.loads(row['source_refs']).get(object_name)
            bindings = {}
            if raw is not None:
                source = json.loads(self.store.read_artifact(project_id, ArtifactRef.from_dict(raw)))
                from aps_app.code.storage import pinned_bindings
                saved = pinned_bindings(connection, project_id, row, object_name, raw, source)
                bindings = {key: target for key, target in saved.items()
                            if contains(access['read_paths'], encode(('items', target)))}
            else:
                item = self._snapshot(project_id, row).to_dict().get('items', {}).get(object_name)
                if item is None or item.get('type') != 'PipelineDefinition':
                    raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Вычислительный граф не найден')
            return {'revision': row['id'], 'object_name': object_name, 'bindings': bindings,
                    'pinned_inputs': raw is not None and source.get('format_id') == 'aps-project-source-2.0'}

    def _graph_source(self, connection, project_id, row, project, access, origin, entity, bindings, *, preview=False):
        from aps_app.code.managed import generate, patch
        from aps_app.code.storage import read_source
        from aps_app.projects.uploads import registered_files
        def file_names():
            return registered_files(connection, project_id) if contains(access['read_paths'], '') else {}
        def read_input(name):
            require(access, 'read', path=encode(('items', name)))
            item = project.get_item(name)
            if item is None:
                raise PlannerError('SOURCE_BINDINGS_INVALID', 'Вход отсутствует в выбранной ревизии')
            return item.to_dict()

        if origin:
            source = read_source(self, project_id, row, project, access, origin, connection=connection)
            if source.get('format_id') == 'aps-project-source-2.0':
                from aps_app.code.project_source import patch as patch_project
                if isinstance(bindings,dict) and set(bindings)==set(source['bindings']) and bindings!=source['bindings']:
                    from aps_app.code.physical_sources import attach
                    source = attach(source, read_input)
                files = source['files']
                if isinstance(bindings, dict) and set(bindings) == set(source['bindings']) and (not preview or bindings != source['bindings']):
                    from aps_app.code.input_versions import export
                    # Authored world files carry these values directly.
                    versioned = {alias:old if alias in source['manifest'].get('physical_worlds',{}) else bindings[alias]
                                 for alias,old in source['bindings'].items()}
                    files = export(source['manifest'], files, source['bindings'], versioned, read_input)
                parsed = patch_project(source['manifest'], files, entity, bindings=bindings)
                if bindings and bindings != source['bindings'] and parsed.manifest.get('physical_worlds'):
                    from aps_app.code.physical_sources import refresh
                    parsed = refresh(parsed, source['bindings'], bindings, read_input, registered_files=file_names())
                return parsed.document()
            else:
                return patch(source['source_text'], entity).document()
        if bindings and contains(access['read_paths'], ''):
            from aps_app.code.physical_sources import board_program
            require(access, 'read', path='')
            try:
                return board_program(entity, bindings, read_input=None if preview else read_input, input_files=None if preview else file_names()).document()
            except PlannerError as error:
                # A non-sequential graph retains the literal PipelineDefinition representation.
                if error.code not in {'1287_SOURCE_ORDER_UNSUPPORTED', '1296_SOURCE_REFERENCE_UNSUPPORTED', '1298_SOURCE_ROUNDTRIP', '0947_PROJECT_SOURCE_INVALID'}:
                    raise
        return generate(entity).document()

    def preview_world(self, project_id, branch_id, actor, *, revision, entity, source_text=None, previous_source=None, file_selection=None):
        from planner.world_files import file_roles, select_file, selected_files
        from planner.world_source import read_world_source, refresh_world_source, render_world
        if file_selection is not None and (not isinstance(file_selection,dict)
                or file_selection and (set(file_selection) != {'owner','role','name'}
                or not all(isinstance(v,str) for v in file_selection.values()))
                or source_text is not None or previous_source is not None):
            raise PlannerError('INPUT_INVALID','Выберите таблицу мира и зарегистрированный файл')
        if not isinstance(entity, dict) or not isinstance(entity.get('name'), str) or not isinstance(entity.get('data'), dict):
            raise PlannerError('INPUT_INVALID', 'Укажите состав мира')
        if any(not isinstance(text, str) or len(text.encode()) > 1_000_000
               for text in (source_text, previous_source) if text is not None):
            raise PlannerError('INPUT_INVALID', 'Текст мира превышает допустимый размер')
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path='')
            self._branch(connection, project_id, branch_id)
            project = self._snapshot(project_id, self._revision(connection, project_id, revision))
            models = {}
            for binding in entity['data'].get('model_bindings', []):
                if not isinstance(binding, dict) or not isinstance(binding.get('input_ref'), str):
                    raise PlannerError('INPUT_INVALID', 'Укажите вход для модели')
                name = binding['input_ref']
                item = project.get_item(name)
                if item is not None:
                    models[name] = item.to_dict()
            from aps_app.projects.uploads import registered_files
            has_tables = bool(file_roles(entity, models))
            needs_files = file_selection is not None or has_tables or source_text and 'world.input_file' in source_text
            choices = registered_files(connection, project_id) if needs_files else {}
        try:
            if file_selection == {}:
                return {'roles': file_roles(entity, models, registered_files=choices),
                        'filenames': sorted(name for name, ref in choices.items() if ref is not None)}
            if file_selection is not None:
                return select_file(entity, models, registered_files=choices, **file_selection)
            if source_text is None:
                preview = render_world(entity, models, explicit_models=has_tables,
                                       input_files=selected_files(entity, models, choices))
                if previous_source:
                    preview['source_text'] = refresh_world_source(previous_source, preview['source_text'])
                return preview
            return read_world_source(source_text, entity, models, registered_files=choices)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, SyntaxError, RecursionError) as error:
            raise PlannerError('INPUT_INVALID', f'Проверьте описание мира. {error}') from error

    def preview_graph(self, project_id, branch_id, actor, *, revision, entity, bindings, source_origin=None):
        """Project the current draft without storing a revision or a workspace file."""
        if not isinstance(entity, dict) or entity.get('type') != 'PipelineDefinition' or not isinstance(bindings, dict):
            raise PlannerError('INPUT_INVALID', 'Укажите вычислительный граф и его входы')
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            self._branch(connection, project_id, branch_id)
            require(access, 'read', path='')
            row = self._revision(connection, project_id, revision)
            project = self._snapshot(project_id, row) if source_origin else None
            source = self._graph_source(connection, project_id, row, project, access, source_origin, entity, bindings, preview=True)
            return {key: source[key] for key in ('source_text', 'source_map', 'source_path') if key in source}

    def read_source(self, project_id, branch_id, actor, *, object_name, revision=None):
        from aps_app.code.storage import read_source
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            branch = self._branch(connection, project_id, branch_id)
            row = self._revision(connection, project_id, revision or branch['head_revision'])
            source = read_source(self, project_id, row, self._snapshot(project_id, row), access, object_name, connection=connection)
            # Lineage is service metadata. A graph-scoped reader must not learn
            # names of other configurations through a source sidecar.
            source.pop('source_parent', None)
            return source | {'revision': row['id'], 'object_name': object_name}

    def read_preparation(self, project_id, branch_id, actor, *, object_name, revision=None):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path='')
            branch = self._branch(connection, project_id, branch_id)
            row = self._revision(connection, project_id, revision or branch['head_revision'])
            reference = json.loads(row['prepared_refs']).get(object_name)
            if reference is None:
                return {'status': 'not_prepared', 'object_name': object_name, 'revision': row['id']}
            document = json.loads(self.store.read_artifact(project_id, ArtifactRef.from_dict(reference)))
            snapshot = self._snapshot(project_id, row)
            item = snapshot.to_dict().get('items', {}).get(object_name)
            if item is None or digest(item) != document['entity_hash']:
                raise PlannerError('PREPARATION_INTEGRITY', 'Происхождение не соответствует сохранённой конфигурации')
            return document | {'status': 'prepared_snapshot', 'revision': row['id'], 'object_name': object_name}

    def read_draft(self, project_id, draft_id, actor):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            row = connection.execute(select(drafts).where(drafts.c.project_id == project_id,
                drafts.c.id == draft_id, drafts.c.user_id == actor)).mappings().first()
            if row is None:
                raise PlannerError('DRAFT_NOT_FOUND', 'Черновик не найден')
            payload = json.loads(row['payload'])
            require(access, 'read', path=encode(('items', payload['entity']['name'])))
            return dict(row) | {'payload': payload}

    @staticmethod
    def _page(limit, offset):
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
            raise PlannerError('PAGE_INVALID', 'Нужна ограниченная страница')

    def events(self, project_id, actor, *, after=0, limit=100):
        self._page(limit, after)
        with self.database.transaction(write=True) as connection:
            project, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'read')
            if after > project['event_cursor']:
                raise PlannerError('EVENT_CURSOR_INVALID', 'Cursor опережает журнал; загрузите свежий снимок')
            deliver_job_events(connection, project_id)
            rows = [public_event(row) for row in connection.execute(select(events).where(
                events.c.project_id == project_id, events.c.cursor > after).order_by(events.c.cursor).limit(limit)).mappings()]
            from aps_app.projects.access import contains
            visible = rows if contains(access['read_paths'], '') else [row for row in rows
                if not row['run_id'] and not row['kind'].startswith('docs.')
                and (not row['entity_ref'] or contains(access['read_paths'], row['entity_ref']))]
            if not contains(access['read_paths'], ''):
                for event in visible:
                    previous = event['payload'].get('previous_graph')
                    if previous and not contains(access['read_paths'], encode(('items', previous))):
                        event['payload'].pop('previous_graph')
            head = connection.execute(select(projects.c.event_cursor).where(projects.c.id == project_id)).scalar_one()
            return {'events': visible, 'cursor': rows[-1]['cursor'] if rows else after, 'head_cursor': head}

    def submit(self, project_id, branch_id, actor, *, revision, operation, object_name,
               attributes, request_key, attribution=None, environment=None, publication=None):
        """One transaction accepts queue identity, source revision and network key.

        This first route requires reading the entire submitted snapshot. A scoped
        editor can edit/fork but cannot dispatch hidden inputs by naming a graph.
        """
        if self.jobs is None:
            raise PlannerError('QUEUE_UNAVAILABLE', 'Очередь не подключена')
        attribution = attribution or {}
        if (not isinstance(attribution, dict) or set(attribution) - {'credential_id', 'agent_id'}
                or any(value is not None and (not isinstance(value, str) or len(value) > 128)
                       for value in attribution.values())):
            raise PlannerError('INPUT_INVALID', 'Некорректные сведения об инициаторе')
        if (not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)
                or not isinstance(revision, str) or not isinstance(operation, str)
                or not isinstance(object_name, str) or not isinstance(attributes, dict)):
            raise PlannerError('INPUT_INVALID', 'Нужны Idempotency-Key, ревизия и параметры операции')
        request_hash = digest({'branch': branch_id, 'revision': revision, 'operation': operation,
                               'object_name': object_name, 'attributes': attributes,
                               **({'environment': environment} if environment is not None else {})})
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'run')
            require(access, 'read', path='')
        with self.store.lock(project_id), self.database.transaction(write=True) as connection:
            _, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'run')
            require(access, 'read', path='')
            self._branch(connection, project_id, branch_id)
            previous = connection.execute(select(submissions).where(submissions.c.project_id == project_id,
                submissions.c.user_id == actor, submissions.c.request_key == request_key)).mappings().first()
            if previous is not None:
                if previous['request_hash'] != request_hash:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другой заявке')
                if publication is not None:
                    return publication.reused(connection, previous)
                return {'job_id': previous['job_id'], 'revision': previous['revision'], 'reused': True}
            if publication is not None:
                publication.check(connection, capability='run')
            row = self._revision(connection, project_id, revision)
            selected_environment = None
            if environment is not None or self.default_environment:
                from aps_app.catalogue.store import EnvironmentStore
                identifier, requested_revision = self.default_environment, None
                if environment is not None:
                    if (not isinstance(environment, dict) or set(environment) != {'id', 'revision'}
                            or not isinstance(environment['id'], str) or type(environment['revision']) is not int):
                        raise PlannerError('ENVIRONMENT_INVALID', 'Нужны ID и revision выбранного окружения')
                    identifier, requested_revision = environment['id'], environment['revision']
                selected_environment = EnvironmentStore(self.database).select(identifier, requested_revision, connection=connection)
            snapshot = self._snapshot(project_id, row)
            same_plugins = self.plugins is None or tuple(map(id, self.plugins)) == tuple(map(id, self.jobs.registry.application_plugins()))
            if same_plugins and operation not in PIPELINE_OPERATIONS:
                # Plain operations have no nested graph permissions to inspect.
                # JobManager remains the mandatory validation/normalization and
                # environment boundary; reuse its immutable installed catalogue.
                descriptors = [self.jobs.catalogue.resolve(operation, attributes)]
            else:
                with MissionPlanner(snapshot, plugins=self.plugins, artifact_store=self.store) as planner:
                    descriptors = request_operations(planner, operation, object_name, attributes)
            require_run_permissions(descriptors)
            context = {'project_id': project_id, 'branch_id': branch_id, 'revision': revision, 'user_id': actor,
                       **attribution}
            if publication is not None:
                context['workspace'] = publication.context
            source_ref = json.loads(row['source_refs']).get(object_name)
            if source_ref and operation in PIPELINE_OPERATIONS:
                from aps_app.code.storage import read_source
                source = read_source(self, project_id, row, snapshot, access, object_name, connection=connection)
                if source.get('format_id') == 'aps-project-source-2.0' and attributes.get('bindings') != source['bindings']:
                    raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Inputs запуска должны совпадать с принятым исходным проектом')
                if source.get('format_id') == 'aps-project-source-2.0':
                    from aps_app.projects.bound_inputs import verify_bound_inputs
                    verify_bound_inputs(self, project_id, row, snapshot, source['manifest'], source['files'], source['bindings'], connection=connection)
                context['workflow_source'] = {'artifact': source_ref, 'source_hash': source['source_hash'],
                                               'format_id': source['format_id']}
            pinned_inputs = self._revision_inputs(project_id, row)
            job = self.jobs.enqueue(project_id, operation, object_name, attributes, actor, row['fingerprint'],
                project_snapshot=snapshot, revision_context=context, connection=connection,
                selected_environment=selected_environment, model_inputs=pinned_inputs if pinned_inputs and pinned_inputs.get('soap') else None)
            connection.execute(insert(submissions).values(project_id=project_id, user_id=actor,
                request_key=request_key, request_hash=request_hash, job_id=job['id'], branch_id=branch_id, revision=revision))
            published = publication.submitted(connection, job['id'], revision) if publication is not None else {}
            append_event(connection, project_id, 'job.submitted', branch_id, revision, run_id=job['id'],
                         payload={'status': 'QUEUED', 'requested': None, 'version': job['version']})
            return {'job_id': job['id'], 'revision': revision, 'reused': False, **published}

    def _published_calendar_view(self, project_id):
        """Share a verified read-only MSB snapshot across concurrent chart/window requests."""
        from planner.domain.publications import validate_publications
        from planner.storage.local_project_store import safe_path
        path = safe_path(self.store.project_path(project_id), 'project.json')
        def identity():
            info = path.stat()
            return (project_id, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
        with self._published_lock:
            key = identity()
            if self._published_view is not None and self._published_view[0] == key:
                return self._published_view[1]
            # Never keep an old or oversized project alive as a side effect of plotting.
            self._published_view = None
            project = self.store.open(project_id)
            data = project, validate_publications(project)
            if key[-1] <= 8 * 1024**2 and identity() == key:
                self._published_view = key, data
            return data

    def read_job(self, project_id, job_id, actor, *, result=False, field=None, step=None, calendar=False, variant=None, offset=0, limit=50, plot_field=None, start_s=None, end_s=None, group_offset=0, group_limit=8, line_context=False, solver_section='both', constraint_goal=None, constraint_action=None, cursor_s=None, resource_id=None, dataset=None, station_a=None, station_b=None):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path='')
            submission = connection.execute(select(submissions).where(submissions.c.project_id == project_id,
                submissions.c.job_id == job_id)).mappings().first()
            if submission is None:
                raise PlannerError('JOB_NOT_FOUND', 'Задание не найдено')
            job = self.jobs.queue.get(job_id, connection=connection)
            if not result and field is None and not calendar:
                return self._job_state(job, submission)
            if job['status'] != 'COMPLETE':
                raise PlannerError('JOB_NOT_COMPLETE', 'Результат ещё не опубликован')
            if calendar:
                project, publications = self._published_calendar_view(project_id)
            else:
                from planner.domain.publications import validate_publications
                project = self.store.open(project_id)
                publications = validate_publications(project)
            output = project.get_item(job['result_name']) if job['result_name'] else None
            if calendar == 'outputs':
                from aps_app.projects.calendar import outputs
                from aps_app.projects.benchmark_view import benchmark_steps
                from itertools import islice
                self._page(limit, offset)
                rows = list(islice(outputs(project, publications, output, job['operation']), offset, offset+limit+1))
                steps=benchmark_steps(output) if offset==0 else []
                return {'revision': submission['revision'], 'outputs': rows[:limit], **({'benchmark_steps':steps} if steps else {}),
                        'next_offset': offset+limit if len(rows)>limit else None}
            if calendar=='benchmark':
                from aps_app.projects.benchmark_view import benchmark_page
                self._page(limit,offset)
                return benchmark_page(self.store,project,publications,output,job['operation'],step,offset,limit)
            if calendar:
                from planner.domain.run_outputs import selected_plan
                plan, source = selected_plan(project, publications, output, job['operation'], step, variant)
                if calendar in ('map','orbit'):
                    from aps_app.projects.calendar_spatial import spatial_view
                    return spatial_view(plan,{**source,'job':job_id,'step':step,'revision':submission['revision']},
                        layer=calendar,t=cursor_s,start=start_s,end=end_s,resource=resource_id,project=project,
                        publications=publications,job=job,output=output,step=step,store=self.store)
                world = None
                if calendar == 'window' or (calendar == 'series' and plot_field is None and plan.scenario.config.get('system_programs')):
                    stamp = plan.scenario.provenance.get('system_program', {})
                    name = stamp.get('system_name')
                    if name:
                        # Branch inputs belong to the job's immutable revision; the published view can contain outputs only.
                        revision = self._revision(connection,project_id,submission['revision'])
                        item = self._snapshot(project_id,revision).get_item(name)
                        if isinstance(item, DataProduct) and digest(item.data) == stamp.get('system_hash'):
                            world = item.data
                if calendar == 'window':
                    from aps_app.projects.calendar import window
                    from aps_app.projects.calendar_series import channels, saved_rows
                    twins = [owner for _,_,_,owner,field_name in channels(project,publications,job,output,plan,step)
                             if field_name=='telemetry']
                    executed = saved_rows(self.store, project_id, twins[0], 'executed_actions') if len(twins)==1 else ()
                    trace = saved_rows(self.store, project_id, plan, 'state_trace') if plan.scenario.scenario=='antennaarray' or plan.scenario.config.get('ground_drive') else None
                    participants = []
                    if len(twins) == 1 and plan.scenario.config.get('system_programs'):
                        receipts = twins[0].provenance.get('model_results') or {}
                        models = {ref['name']: model for model, ref in receipts.items()}
                        for _, _, _, owner, field_name in channels(project, publications, job, output, plan, step, participants=True):
                            if field_name == 'telemetry' and owner.name in models:
                                participants.append((models[owner.name], saved_rows(self.store, project_id, owner, 'telemetry')))
                    elif len(twins) == 1 and plan.scenario.scenario in ('spacecraft','svlbi') and any(
                        'axis_drive' in link.get('mount', {}) for action in plan.actions
                        if action.kind.startswith('downlink') for link in action.parameters.get('ground_links', [])
                    ):
                        participants.append((None, saved_rows(self.store, project_id, twins[0], 'telemetry')))
                    return window(plan,{**source,'job':job_id,'step':step,'revision':submission['revision']},
                        start_s=start_s,end_s=end_s,offset=offset,limit=limit,world=world,executed=executed,trace=trace,participants=participants)
                if calendar == 'baselines':
                    from aps_app.projects.calendar_baselines import baseline_page
                    self._page(limit,offset)
                    return baseline_page(project,publications,job,output,plan,step,self.store,
                                         dataset=dataset,a=station_a,b=station_b,offset=offset,limit=limit)
                if calendar == 'solver':
                    from aps_app.projects.calendar_solver import inspector
                    return inspector(plan,section=solver_section,goal=constraint_goal)
                if calendar == 'series':
                    from aps_app.projects.calendar_series import project_series
                    return project_series(project, publications, job, output, plan, step, plot_field, start_s, end_s,
                                          store=self.store, world=world, group_offset=group_offset, group_limit=group_limit, line_context=line_context, constraint_goal=constraint_goal, constraint_action=constraint_action)
                return plan, {**source, 'job': job_id, 'step': step, 'revision': submission['revision']}
            if field is not None:
                from aps_app.projects.run_value import recorded_value
                return {'revision': submission['revision'], 'job_id': job_id,
                        **recorded_value(project, publications, output, operation=job['operation'], step=step, path=field)}
            return {'revision': submission['revision'], 'manifest': project.get_item(job_id).to_dict(),
                    'result': output.to_dict() if output is not None else None}

    def calendar_window(self, project_id, job_id, actor, *, step=None, variant=None, start_s=None, end_s=None, offset=0, limit=100):
        return self.read_job(project_id,job_id,actor,calendar='window',step=step,variant=variant,
                             start_s=start_s,end_s=end_s,offset=offset,limit=limit)

    def calendar_version(self, project_id, branch_id, actor, *, job, step, base_revision, name, changes, request_key,
                         variant=None, expected_source=None, source_guard):
        if not isinstance(job, str) or step is not None and not isinstance(step, str):
            raise PlannerError('INPUT_INVALID', 'Нужны ID задания и выбранный шаг')
        plan, source = self.read_job(project_id, job, actor, calendar=True, step=step, variant=variant)
        if expected_source is not None and source != expected_source:
            raise PlannerError('CALENDAR_SOURCE_INVALID', 'Результат не совпадает с выбранным входом')
        program = bool(changes) and 'system_program' in plan.scenario.provenance
        if program:
            from aps_app.projects.calendar import revised_program
            value = revised_program(self, project_id, branch_id, actor, plan, source, name, changes).to_dict()
        else:
            value = {'type': 'ScheduleCandidate', 'name': name, 'from_run': source, 'changes': changes}
        source_guard(value)
        saved = self.configure(project_id, branch_id, actor, base_revision=base_revision, entity=value,
                               full_source_read=True, request_key=request_key)
        return {**saved, 'kind': 'program' if program else 'schedule'}

    def submission_receipt(self, project_id, actor, request_key):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path='')
            row = connection.execute(select(submissions).where(submissions.c.project_id == project_id,
                submissions.c.user_id == actor, submissions.c.request_key == request_key)).mappings().first()
            if row is None:
                raise PlannerError('SUBMISSION_NOT_FOUND', 'Принятая заявка с этим ключом пока не найдена')
            return {'job_id': row['job_id'], 'revision': row['revision'], 'branch_id': row['branch_id']}

    def command_receipt(self, project_id, job_id, actor, request_key):
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read', path='')
            row = connection.execute(select(job_commands.c.response).where(job_commands.c.project_id == project_id,
                job_commands.c.user_id == actor, job_commands.c.job_id == job_id,
                job_commands.c.request_key == request_key)).scalar_one_or_none()
            if row is None:
                raise PlannerError('COMMAND_NOT_FOUND', 'Подтверждение команды пока не найдено')
            return json.loads(row)

    @staticmethod
    def _job_state(job, submission):
        phase = {'pause': 'PAUSING', 'cancel': 'CANCELLING'}.get(job['requested'], job['status']) if job['status'] == 'RUNNING' else job['status']
        reference = ({'project_id': job['project_id'], 'job_id': job['id'], 'revision': submission['revision'],
                      'entity_name': job['result_name'], 'manifest_name': job['id']} if job['status'] == 'COMPLETE' else None)
        return {key: job[key] for key in ('id', 'status', 'requested', 'version', 'progress', 'error', 'result_name',
                'resource_wait', 'resource_allocation')} | {
            'compute_budget': job['attributes'].get('compute_budget', {}),
            'branch_id': submission['branch_id'], 'revision': submission['revision'], 'phase': phase, 'result_ref': reference}

    def control_job(self, project_id, job_id, actor, *, action, expected_version, request_key):
        if (not isinstance(action, str) or action not in {'pause', 'resume', 'cancel'} or type(expected_version) is not int or expected_version < 0
                or not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('INPUT_INVALID', 'Нужны действие, версия состояния и Idempotency-Key')
        request_hash = digest({'job_id': job_id, 'action': action, 'expected_version': expected_version})
        with self.database.transaction(write=True) as connection:
            project, access = self._access(connection, project_id, actor, lock=True)
            require(access, 'run')
            require(access, 'read', path='')
            source = connection.execute(select(submissions).where(submissions.c.project_id == project_id,
                submissions.c.job_id == job_id)).mappings().first()
            if source is None:
                raise PlannerError('JOB_NOT_FOUND', 'Задание не найдено')
            if actor not in {source['user_id'], project['owner']}:
                raise PlannerError('PROJECT_FORBIDDEN', 'Управлять заданием может его автор или владелец проекта')
            previous = connection.execute(select(job_commands).where(job_commands.c.project_id == project_id,
                job_commands.c.user_id == actor, job_commands.c.request_key == request_key)).mappings().first()
            if previous is not None:
                if previous['request_hash'] != request_hash:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другой команде')
                return json.loads(previous['response']) | {'reused': True}
            job = self.jobs.request(job_id, action, connection=connection, expected_version=expected_version)
            response = self._job_state(job, source)
            connection.execute(insert(job_commands).values(project_id=project_id, user_id=actor, request_key=request_key,
                request_hash=request_hash, job_id=job_id, response=wire(response)))
            return response | {'reused': False}

    def read_log(self, project_id, job_id, actor, *, offset=0, limit=65536):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 65536:
            raise PlannerError('PAGE_INVALID', 'Нужен byte offset и размер страницы до 64 KiB')
        job = self.read_job(project_id, job_id, actor)
        terminal = job['status'] in {'COMPLETE', 'FAILED', 'CANCELLED', 'UNKNOWN_EXTERNAL_OUTCOME'}
        directory = None
        try:
            directory = os.open(self.store.projects, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            for name in (project_id, 'runs', job_id):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            descriptor = os.open('worker.log', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise PlannerError('LOG_PATH_INVALID', 'Журнал должен быть обычным файлом')
                if offset > info.st_size:
                    raise PlannerError('LOG_CURSOR_INVALID', 'Журнал короче cursor; прочитайте его с начала')
                stream.seek(offset)
                content = stream.read(limit)
            return {'offset': offset, 'next_offset': offset + len(content), 'size_bytes': info.st_size,
                    'data_base64': base64.b64encode(content).decode(), 'available': True,
                    'at_end': offset + len(content) >= info.st_size, 'terminal': terminal}
        except FileNotFoundError:
            if offset:
                raise PlannerError('LOG_CURSOR_INVALID', 'Журнал пока недоступен; cursor должен быть нулевым') from None
            return {'offset': 0, 'next_offset': 0, 'size_bytes': 0, 'data_base64': '',
                    'available': False, 'at_end': True, 'terminal': terminal}
        except OSError:
            raise PlannerError('LOG_PATH_INVALID', 'Журнал недоступен по разрешённому пути') from None
        finally:
            if directory is not None:
                os.close(directory)
