"""Owner-selected public revisions, separate from membership and private branch access."""

import json

from sqlalchemy import delete, or_, select, update

from aps_app.projects.code.storage import read_source
from aps_app.projects.events import append_event
from aps_app.db.schema import members, projects
from aps_app.projects.access import policy, project_view, require
from planner.errors import PlannerError
from planner.domain.content import digest


class ProjectSharing:
    def search_projects(self, query, search):
        if len(search) > 256:
            raise PlannerError('PROJECT_SEARCH_LIMIT', 'Строка поиска длиннее 256 символов')
        term = search.strip()
        if not term:
            return query
        term = term.casefold()
        return query.where(or_(projects.c.title_folded.contains(term, autoescape=True),
                               projects.c.id.contains(term, autoescape=True)))

    def public_catalogue(self, *, after='', limit=30, search=''):
        self._page(limit, 0)
        with self.database.transaction() as connection:
            query = select(projects.c.id, projects.c.title, projects.c.public_revision.label('revision')).where(
                projects.c.ready == 1, projects.c.public_revision.is_not(None), projects.c.id > after)
            rows = connection.execute(self.search_projects(query, search)
                .order_by(projects.c.id).limit(limit + 1)).mappings().all()
            return {'projects': [dict(row) for row in rows[:limit]],
                    'next_after': rows[limit - 1]['id'] if len(rows) > limit else None}

    def remove_project(self, project_id, actor):
        with self.database.transaction(write=True) as connection:
            row = connection.execute(select(projects.c.owner, projects.c.ready).where(
                projects.c.id == project_id).with_for_update()).first()
            if row is None or row.owner != actor:
                self._access(connection, project_id, actor)
                raise PlannerError('PROJECT_FORBIDDEN', 'Удалить проект может только владелец')
            if row.ready:
                # Keep the protected namespace and pinned results available to existing jobs.
                append_event(connection, project_id, 'project.deleted')
                connection.execute(update(projects).where(projects.c.id == project_id)
                                   .values(ready=0, public_revision=None))
                connection.execute(delete(members).where(members.c.project_id == project_id))
            elif connection.execute(select(members.c.user_id).where(
                    members.c.project_id == project_id).limit(1)).first():
                raise PlannerError('PROJECT_NOT_FOUND', 'Проект ещё не создан')
            return {'deleted': True}

    def visibility(self, project_id, actor):
        with self.database.transaction() as connection:
            project, _ = self._access(connection, project_id, actor)
            if actor != project['owner']:
                raise PlannerError('PROJECT_FORBIDDEN', 'Публикацией управляет владелец')
            return {'revision': project['public_revision'], 'version': project['visibility_version']}

    def set_visibility(self, project_id, actor, *, revision, version):
        if type(version) is not int or version < 0 or revision is not None and not isinstance(revision, str):
            raise PlannerError('PROJECT_VISIBILITY_REQUEST', 'Нужны версия видимости и ревизия или null')
        with self.database.transaction(write=True) as connection:
            project, _ = self._access(connection, project_id, actor, lock=True)
            if project['owner'] != actor:
                raise PlannerError('PROJECT_FORBIDDEN', 'Публикацией управляет владелец')
            current = project['visibility_version']
            if project['public_revision'] == revision and version in (current, current - 1):
                return {'revision': revision, 'version': current}
            if version != current:
                raise PlannerError('REVISION_CONFLICT', 'Условия публикации изменились. Обновите сведения.')
            if revision is not None:
                self._revision(connection, project_id, revision)
            connection.execute(update(projects).where(projects.c.id == project_id).values(
                public_revision=revision, visibility_version=current + 1))
            append_event(connection, project_id, 'visibility.changed', revision=revision)
            return {'revision': revision, 'version': current + 1}

    def public_snapshot(self, project_id, actor, *, revision, graph=None, status_only=False):
        with self.database.transaction() as connection:
            project = connection.execute(select(projects.c.title).where(projects.c.id == project_id,
                projects.c.ready == 1, projects.c.public_revision == revision)).first()
            if project is None or not revision:
                raise PlannerError('PROJECT_NOT_FOUND', 'Публикация недоступна')
            own = connection.execute(select(members.c.policy).where(members.c.project_id == project_id,
                members.c.user_id == actor)).scalar_one_or_none()
            access = json.loads(own) if own is not None else policy('reader')
            require(access, 'read')
            if status_only:
                return {'revision': revision, 'scope_key': digest(access['read_paths'])}
            row = self._revision(connection, project_id, revision)
            snapshot = self._snapshot(project_id, row)
            if graph is not None:
                require(access, 'read', path='')
                source = read_source(self, project_id, row, snapshot, access, graph)
                # Publish declared code only. Workspace receipts stay in the member API.
                return {key: source[key] for key in ('source_text', 'source_hash', 'source_path', 'manifest',
                        'files', 'bundle_hash', 'source_map') if key in source} | {'revision': revision, 'object_name': graph}
            document = snapshot.to_dict()
            full_read = '' in access['read_paths']
            return {**self._input_preview(project_id, row, access, document),
                    'project_id': project_id, 'title': project.title, 'revision': revision, 'full_read': full_read,
                    'active_workflow': self._active_workflow(connection, row, document) if full_read else None,
                    'project': project_view(document, access['read_paths'])}
