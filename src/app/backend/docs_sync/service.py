"""Git-backed articles with durable drafts and explicit local/remote outcomes."""

import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager

from sqlalchemy import insert, select, update

from aps_app.projects.events import append_event
from aps_app.db.schema import doc_remotes, doc_requests
from aps_app.docs_sync.git import MAX_TEXT, GitBook, article_path, commit_id
from aps_app.projects.access import contains, require
from planner.errors import PlannerError
from planner.domain.content import digest


class Documentation:
    def __init__(self, projects):
        self.projects = projects
        self.database = projects.database

    def _access(self, connection, project, actor, *, edit=False):
        _, access = self.projects._access(connection, project, actor, lock=edit)
        require(access, 'docs.edit' if edit else 'read')
        if not contains(access['read_paths'], ''):
            raise PlannerError('DOC_FULL_READ_REQUIRED', 'Статьи проекта пока требуют чтения всей конфигурации')
        return access

    def book(self, project):
        # Call only after looking up the server-generated project ID.
        if not re.fullmatch('aps_[a-f0-9]{32}', project):
            raise PlannerError('PROJECT_NOT_FOUND', 'Проект недоступен')
        from planner.storage.local_project_store import safe_path
        return GitBook(safe_path(self.projects.store.project_path(project), '.aps/git/docs.git'))

    @contextmanager
    def _lock(self, project, actor, *, edit=False):
        # Check membership before touching any project path, then recheck it
        # inside each mutation transaction while holding the project row lock.
        with self.database.transaction() as connection:
            self._access(connection, project, actor, edit=edit)
        with self.projects.store.lock(project):
            yield

    def _recover(self, connection, project, book):
        head = book.head()
        pending = connection.execute(select(doc_requests).where(doc_requests.c.project_id == project,
            doc_requests.c.status == 'PREPARED')).mappings()
        for row in pending:
            if book.contains(row['commit_sha'], head):
                connection.execute(update(doc_requests).where(doc_requests.c.id == row['id']).values(
                    status='SAVED', sync_status='PENDING', error_code=None))
                append_event(connection, project, 'docs.saved')
        return head

    def list(self, project, actor, *, query=''):
        with self._lock(project, actor), self.database.transaction(write=True) as connection:
            access = self._access(connection, project, actor)
            book = self.book(project)
            head = self._recover(connection, project, book)
            remote = connection.execute(select(doc_remotes.c.revision, doc_remotes.c.branch,
                doc_remotes.c.synced_head).where(doc_remotes.c.project_id == project)).mappings().first()
            latest = connection.execute(select(doc_requests.c.sync_status, doc_requests.c.error_code).where(
                doc_requests.c.project_id == project, doc_requests.c.status == 'SAVED',
                doc_requests.c.commit_sha == head).limit(1)).mappings().first()
            pages = book.search(head, query) if query else book.pages(head)
            return {'head': head, 'pages': pages, 'can_edit': 'docs.edit' in access['capabilities'],
                'remote': dict(remote) if remote else None,
                'sync_status': 'NOT_CONFIGURED' if remote is None else 'SYNCED' if remote['synced_head'] == head
                    else latest['sync_status'] if latest else 'PENDING',
                'sync_error': latest['error_code'] if latest else None}

    def read(self, project, actor, path, *, revision=None):
        filename = article_path(path)
        with self._lock(project, actor), self.database.transaction() as connection:
            self._access(connection, project, actor)
            book = self.book(project)
            head = book.head()
            revision = commit_id(revision) if revision else head
            if revision and not book.contains(revision, head):
                raise PlannerError('DOC_NOT_FOUND', 'Версия статьи не найдена')
            if path not in book.pages(revision):
                raise PlannerError('DOC_NOT_FOUND', 'Статья не найдена')
            subjects = json.loads(book.read('.aps/subjects.json', revision) or '{}')
            subject = subjects.get(path)
            contracts = self.projects.jobs.catalogue.describe()
            current = contracts.get(subject['id']) if subject else None
            markdown = book.read(filename, revision)
            return {'path': path, 'commit': revision, 'head': head, 'markdown': markdown,
                'sha256': hashlib.sha256(markdown.encode()).hexdigest(),
                'subject': subject, 'generated_contract': current,
                'review_required': bool(subject and (current is None or digest(current) != subject['contract_digest']))}

    def history(self, project, actor, path, *, revision=None, offset=0, limit=20):
        article_path(path)
        self.projects._page(limit, offset)
        commit_id(revision)
        with self._lock(project, actor), self.database.transaction(write=True) as connection:
            self._access(connection, project, actor)
            book = self.book(project)
            head = self._recover(connection, project, book)
            anchor = revision or head
            if not book.contains(anchor, head):
                raise PlannerError('DOC_NOT_FOUND', 'Версия книги не найдена')
            rows = book.article_versions(path, anchor, offset=offset, limit=limit + 1)
            page = rows[:limit]
            if page:
                statuses = dict(connection.execute(select(doc_requests.c.commit_sha, doc_requests.c.sync_status)
                    .where(doc_requests.c.project_id == project, doc_requests.c.status == 'SAVED',
                           doc_requests.c.commit_sha.in_([row['commit'] for row in page]))).all())
                for row in page:
                    row['sync_status'] = statuses.get(row['commit'])
            return {'path': path, 'revision': anchor, 'head': head, 'versions': page,
                    'next_offset': offset + len(page) if len(rows) > limit else None}

    def _subject(self, identifier):
        if identifier is None:
            return None
        contracts = self.projects.jobs.catalogue.describe()
        if not isinstance(identifier, str) or identifier not in contracts:
            raise PlannerError('DOC_SUBJECT_INVALID', 'Выберите существующий контракт операции')
        contract = contracts[identifier]
        return {'id': identifier, 'schema_id': contract['schema_id'], 'contract_digest': digest(contract)}

    def save(self, project, actor, *, path, base_commit, markdown, request_key, subject=None):
        article_path(path)
        commit_id(base_commit)
        if (not isinstance(markdown, str) or '\0' in markdown or len(markdown.encode()) > MAX_TEXT
                or not isinstance(request_key, str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('DOC_INPUT_INVALID', 'Нужен Markdown до 1 MiB и ключ сохранения')
        payload = {'path': path, 'base_commit': base_commit, 'markdown': markdown, 'subject': subject}
        request_hash = digest(payload)
        with self._lock(project, actor, edit=True):
            with self.database.transaction(write=True) as connection:
                self._access(connection, project, actor, edit=True)
                book = self.book(project)
                self._recover(connection, project, book)
                previous = connection.execute(select(doc_requests).where(doc_requests.c.project_id == project,
                    doc_requests.c.user_id == actor, doc_requests.c.request_key == request_key)).mappings().first()
                if previous:
                    if previous['request_hash'] != request_hash:
                        raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже обозначает другую правку')
                    row = dict(previous)
                else:
                    row = {'id': uuid.uuid4().hex, 'project_id': project, 'user_id': actor,
                        'request_key': request_key, 'request_hash': request_hash,
                        'payload': json.dumps(payload, ensure_ascii=False), 'status': 'DRAFT', 'commit_sha': None,
                        'sync_status': 'NOT_SUBMITTED', 'error_code': None, 'created_at': time.time()}
                    connection.execute(insert(doc_requests).values(**row))
            if row['status'] in {'SAVED', 'CONFLICT'}:
                return self._receipt(row, book)
            if book.head() != base_commit:
                with self.database.transaction(write=True) as connection:
                    row.update(status='CONFLICT', error_code='0316_DOC_REVISION_CHANGED')
                    connection.execute(update(doc_requests).where(doc_requests.c.id == row['id']).values(
                        status=row['status'], error_code=row['error_code']))
                return self._receipt(row, book)
            if row['commit_sha'] is None:
                # The draft transaction already committed; any Git failure keeps it.
                try:
                    commit = book.prepare(path=path, markdown=markdown, base=base_commit,
                        actor=actor, request_id=row['id'], subject=self._subject(subject))
                except PlannerError as error:
                    with self.database.transaction(write=True) as connection:
                        connection.execute(update(doc_requests).where(doc_requests.c.id == row['id']).values(error_code=error.code))
                    return self._receipt(row | {'error_code': error.code}, book)
                with self.database.transaction(write=True) as connection:
                    self._access(connection, project, actor, edit=True)
                    connection.execute(update(doc_requests).where(doc_requests.c.id == row['id']).values(
                        commit_sha=commit, status='PREPARED', error_code=None))
                row.update(commit_sha=commit, status='PREPARED', error_code=None)
            with self.database.transaction(write=True) as connection:
                self._access(connection, project, actor, edit=True)
                book.publish(row['commit_sha'], base_commit)
                connection.execute(update(doc_requests).where(doc_requests.c.id == row['id']).values(
                    status='SAVED', sync_status='PENDING', error_code=None))
                append_event(connection, project, 'docs.saved')
            return self._receipt(row | {'status': 'SAVED', 'sync_status': 'PENDING'}, book)

    @staticmethod
    def _receipt(row, book):
        return {'draft_id': row['id'], 'status': row['status'], 'commit': row['commit_sha'],
            'current_commit': book.head(), 'sync_status': row['sync_status'], 'error_code': row['error_code']}

    def draft(self, project, actor, identifier):
        with self.database.transaction() as connection:
            self._access(connection, project, actor)
            row = connection.execute(select(doc_requests).where(doc_requests.c.id == identifier,
                doc_requests.c.project_id == project, doc_requests.c.user_id == actor)).mappings().first()
            if row is None:
                raise PlannerError('DOC_NOT_FOUND', 'Черновик не найден')
            payload = json.loads(row['payload'])
            book = self.book(project)
            current = book.head()
            filename = article_path(payload['path'])
            return {'draft_id': identifier, 'status': row['status'], 'base_commit': payload['base_commit'],
                'current_commit': current, 'path': payload['path'], 'proposed': payload['markdown'],
                'base': book.read(filename, payload['base_commit']) if book.contains(payload['base_commit'], current) else '',
                'current': book.read(filename, current)}
