"""Dedicated Git sync role; ordinary push only, never force or silent rebase."""

from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import insert, select, update

from aps_app.projects.events import append_event
from aps_app.db.schema import doc_remotes, doc_requests, projects
from aps_app.docs_sync.git import REF, commit_id
from planner.errors import PlannerError


class GitSynchronizer:
    def __init__(self, documentation):
        self.docs = documentation
        self.database = documentation.database

    def pending(self):
        with self.database.transaction() as connection:
            return list(connection.execute(select(doc_requests.c.project_id).join(doc_remotes,
                doc_requests.c.project_id == doc_remotes.c.project_id).where(doc_requests.c.status == 'SAVED',
                doc_requests.c.sync_status.in_(['PENDING', 'ERROR'])).distinct()
                .order_by(doc_requests.c.project_id).limit(32)).scalars())

    def configure(self, project, url, *, expected_revision=0, allow_local=False):
        """Trusted-node provisioning only; remote settings have no browser route."""
        parsed = urlsplit(url)
        if allow_local:
            if not Path(url).is_absolute() or parsed.scheme:
                raise PlannerError('DOC_REMOTE_INVALID', 'Для local нужен явный абсолютный путь')
        elif (parsed.scheme not in {'https', 'ssh'} or not parsed.hostname or parsed.password
                or parsed.query or parsed.fragment or not parsed.path or '\n' in url or '\0' in url
                or parsed.scheme == 'https' and parsed.username):
            raise PlannerError('DOC_REMOTE_INVALID', 'Нужен HTTPS/SSH remote без секретов в URL')
        with self.docs.projects.store.lock(project), self.database.transaction(write=True) as connection:
            if connection.execute(select(projects.c.id).where(projects.c.id == project, projects.c.ready == 1)).first() is None:
                raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден')
            current = connection.execute(select(doc_remotes).where(doc_remotes.c.project_id == project)).mappings().first()
            revision = current['revision'] if current else 0
            if revision != expected_revision:
                raise PlannerError('DOC_REMOTE_CONFLICT', 'Настройки remote изменились')
            values = {'project_id': project, 'url': url, 'branch': 'aps-docs/' + project,
                'revision': revision + 1, 'allow_local': int(allow_local), 'synced_head': None}
            if current:
                connection.execute(update(doc_remotes).where(doc_remotes.c.project_id == project).values(**values))
            else:
                connection.execute(insert(doc_remotes).values(**values))
            return {key: values[key] for key in ('project_id', 'branch', 'revision')}

    @staticmethod
    def remote_head(book, remote):
        ref = 'refs/heads/' + remote['branch']
        code, result = book.command('ls-remote', '--exit-code', '--refs', remote['url'], ref,
            allowed=(0, 2, 128), network=True, local=bool(remote['allow_local']))
        if code == 128:
            raise PlannerError('DOC_REMOTE_UNAVAILABLE', 'Remote недоступен; локальная версия сохранена')
        if code == 2:
            return None
        lines = result.splitlines()
        if len(lines) != 1 or lines[0].split()[1] != ref:
            raise PlannerError('DOC_REMOTE_INVALID', 'Remote вернул неожиданную ссылку')
        return commit_id(lines[0].split()[0])

    def run(self, project):
        with self.database.transaction() as connection:
            remote = connection.execute(select(doc_remotes).where(doc_remotes.c.project_id == project)).mappings().first()
            if remote is None:
                return {'sync_status': 'NOT_CONFIGURED'}
            remote = dict(remote)
        with self.docs.projects.store.lock(project):
            with self.database.transaction() as connection:
                remote = dict(connection.execute(select(doc_remotes).where(doc_remotes.c.project_id == project)).mappings().one())
            book = self.docs.book(project)
            head = book.head()
            if head is None:
                return {'sync_status': 'EMPTY'}
            status, error, actual = 'PENDING', None, None
            try:
                actual = self.remote_head(book, remote)
                if actual == head:
                    status = 'SYNCED'  # Includes a previously lost push acknowledgement.
                elif actual != remote['synced_head']:
                    status, error = 'CONFLICT', '0310_DOC_REMOTE_DIVERGED'
                else:
                    code, _ = book.command('push', '--porcelain', '--no-verify', remote['url'],
                        REF + ':refs/heads/' + remote['branch'], allowed=(0, 1, 128), network=True,
                        local=bool(remote['allow_local']))
                    actual = self.remote_head(book, remote)
                    if actual == head:
                        status = 'SYNCED'
                    else:
                        status, error = 'ERROR', '0312_DOC_REMOTE_REJECTED' if code == 1 else '0314_DOC_REMOTE_UNCONFIRMED'
            except PlannerError as failure:
                status, error = 'ERROR', failure.code
            with self.database.transaction(write=True) as connection:
                current = connection.execute(select(doc_remotes.c.revision).where(doc_remotes.c.project_id == project)).scalar_one()
                if current != remote['revision']:
                    raise PlannerError('DOC_REMOTE_CONFLICT', 'Настройки remote изменились во время синхронизации')
                self.docs._recover(connection, project, book)
                pending = update(doc_requests).where(doc_requests.c.project_id == project, doc_requests.c.status == 'SAVED')
                if status != 'SYNCED':
                    pending = pending.where(doc_requests.c.sync_status != 'SYNCED')
                connection.execute(pending.values(sync_status=status, error_code=error))
                if status == 'SYNCED':
                    connection.execute(update(doc_remotes).where(doc_remotes.c.project_id == project).values(synced_head=head))
                append_event(connection, project, 'docs.sync')
            return {'sync_status': status, 'error_code': error, 'local_commit': head, 'remote_commit': actual,
                'branch': remote['branch']}
