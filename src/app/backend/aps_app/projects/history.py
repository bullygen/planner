"""Read-only branch and revision history over the accepted project snapshots."""

import json
from itertools import islice

from sqlalchemy import and_, literal, select

from aps_app.db.schema import accounts, branches, revisions
from aps_app.projects.access import encode, project_view, require
from planner.errors import PlannerError
from planner.storage.local_project_store import json_bytes


def _changes(before, after, path=()):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = (*path, key)
            if key not in before:
                yield child, 'added', None, after[key]
            elif key not in after:
                yield child, 'removed', before[key], None
            else:
                yield from _changes(before[key], after[key], child)
    elif json_bytes(before) != json_bytes(after):
        yield path, 'changed', before, after


def _preview(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return {'text': text[:1024], 'truncated': len(text) > 1024}


class ProjectHistory:
    def list_branches(self, project_id, actor, *, after='', limit=30):
        self._page(limit, 0)
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read')
            rows = connection.execute(select(branches.c.id, branches.c.head_revision, branches.c.base_revision,
                branches.c.owner, branches.c.protected, accounts.c.username.label('owner_name'))
                .outerjoin(accounts, accounts.c.id == branches.c.owner)
                .where(branches.c.project_id == project_id, branches.c.id > after)
                .order_by(branches.c.id).limit(limit + 1)).mappings().all()
            return {'branches': [dict(row) for row in rows[:limit]],
                    'next_after': rows[limit - 1]['id'] if len(rows) > limit else None}

    def history(self, project_id, actor, *, revision, limit=20):
        self._page(limit, 0)
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read')
            fields = (revisions.c.id, revisions.c.parent_id, revisions.c.author, revisions.c.created_at)
            chain = select(*fields, literal(0).label('depth')).where(
                revisions.c.project_id == project_id, revisions.c.id == revision).cte('ancestry', recursive=True)
            chain = chain.union_all(select(*fields, chain.c.depth + 1).join_from(chain, revisions,
                and_(revisions.c.project_id == project_id, revisions.c.id == chain.c.parent_id))
                .where(chain.c.depth < limit - 1))
            rows = connection.execute(select(chain.c.id, chain.c.parent_id, chain.c.author, chain.c.created_at,
                accounts.c.username.label('author_name')).outerjoin(accounts, accounts.c.id == chain.c.author)
                .order_by(chain.c.depth)).mappings().all()
            if not rows:
                raise PlannerError('REVISION_NOT_FOUND', 'Ревизия не найдена')
            return {'revisions': [dict(row) for row in rows], 'next_revision': rows[-1]['parent_id']}

    def compare_revisions(self, project_id, actor, *, before, after, offset=0, limit=25):
        self._page(limit, offset)
        if offset > 2**31 - 1:
            raise PlannerError('PAGE_INVALID', 'Слишком большое смещение страницы')
        with self.database.transaction() as connection:
            _, access = self._access(connection, project_id, actor)
            require(access, 'read')
            def view(identity):
                row = self._revision(connection, project_id, identity)
                view = project_view(self._snapshot(project_id, row).to_dict(), access['read_paths'])
                if '' in access['read_paths']:
                    inputs = self._revision_inputs(project_id, row) or {}
                    view['model_inputs'] = {'soap': {
                        name: {'size_bytes': ref['size_bytes'], 'sha256': ref['sha256']}
                        for name, ref in inputs.get('soap', {}).items()}}
                return view
            page = list(islice(_changes(view(before), view(after)), offset, offset + limit + 1))
        changes = [{'path': encode(path), 'kind': kind,
                    'before': _preview(old) if kind != 'added' else None,
                    'after': _preview(new) if kind != 'removed' else None}
                   for path, kind, old, new in page[:limit]]
        return {'before': before, 'after': after, 'changes': changes,
                'next_offset': offset + limit if len(page) > limit else None}
