"""Review pinned working revisions before advancing the protected main branch."""

import json
import re
from datetime import UTC, datetime

from sqlalchemy import and_, insert, literal, select, update

from aps_app.db.schema import accounts, branches, reviews, revisions
from aps_app.projects.access import encode, require
from aps_app.projects.code import board_workflow
from aps_app.projects.events import append_event
from planner import MissionPlanner
from planner.domain import ArtifactRef
from planner.domain.jobs.publications import KEY, validate_publications
from planner.storage.model_inputs import model_files
from planner.errors import PlannerError
from planner.domain.content import digest


def _ancestors(project, revision, name):
    chain = select(revisions.c.id, revisions.c.parent_id, literal(0).label('depth')).where(
        revisions.c.project_id == project, revisions.c.id == revision).cte(name, recursive=True)
    return chain.union_all(select(revisions.c.id, revisions.c.parent_id, chain.c.depth + 1).join_from(
        chain, revisions, and_(revisions.c.project_id == project, revisions.c.id == chain.c.parent_id)))


def _visible(row):
    return {key: value for key, value in row.items() if key != 'decision_hash'}


def _version(items, sources, prepared, name):
    if name not in items:
        return None
    return (digest(items[name]), sources.get(name, {}).get('sha256'), prepared.get(name, {}).get('sha256'))


def _header(document):
    metadata = dict(document['items'].get('metadata', {}))
    metadata['provenance'] = {k: v for k, v in metadata.get('provenance', {}).items() if k != KEY}
    return {key: value for key, value in document.items() if key != 'items'} | {'metadata': metadata}


class ProjectReviews:
    def _review_row(self, connection, project, identity, actor, owner):
        query = select(reviews).where(reviews.c.project_id == project, reviews.c.id == identity)
        if actor != owner:
            query = query.where(reviews.c.author == actor)
        row = connection.execute(query).mappings().first()
        if row is None:
            raise PlannerError('REVIEW_NOT_FOUND', 'Предложение не найдено')
        return row

    def list_reviews(self, project, actor, *, offset=0, limit=25):
        self._page(limit, offset)
        with self.database.transaction() as connection:
            record, access = self._access(connection, project, actor)
            require(access, 'read')
            query = select(reviews).where(reviews.c.project_id == project)
            if record['owner'] != actor:
                query = query.where(reviews.c.author == actor)
            rows = connection.execute(query.order_by(reviews.c.created_at.desc(), reviews.c.id).offset(offset).limit(limit + 1)).mappings().all()
            actors = {actor_id for row in rows[:limit] for actor_id in (row['author'], row['reviewer']) if actor_id}
            names = dict(connection.execute(select(accounts.c.id, accounts.c.username).where(accounts.c.id.in_(actors))).all())
            return {'reviews': [_visible(row) | {'author_name':names.get(row['author']), 'reviewer_name':names.get(row['reviewer'])}
                                for row in rows[:limit]], 'next_offset': offset + limit if len(rows) > limit else None}

    def _review_changes(self, connection, record, author_access, target):
        project = record['project_id']
        def read(identity):
            row = self._revision(connection, project, identity)
            snapshot = self._snapshot(project, row)
            doc = snapshot.to_dict()
            validate_publications(doc)
            return row, snapshot, doc, (doc['items'], json.loads(row['source_refs']), json.loads(row['prepared_refs']))
        _, _, base_doc, base = read(record['base_revision'])
        source_row, _, source_doc, source = read(record['source_revision'])
        target_row, target_snapshot, target_doc, current = read(target)
        workflow = self._active_workflow(connection, source_row, source_doc)
        target_workflow = self._active_workflow(connection, target_row, target_doc)
        if _header(source_doc) != _header(base_doc):
            raise PlannerError('REVIEW_CONFLICT', 'Метаданные корня требуют отдельного согласования')
        changed, additions, conflicts = [], [], []
        for name in sorted((set(base[0]) | set(source[0])) - {'metadata'}):
            old, new = _version(*base, name), _version(*source, name)
            if old == new:
                continue
            require(author_access, 'edit', path=encode(('items', name)))
            changed.append(name)
            now = _version(*current, name)
            if now == new:
                continue
            if new is not None and board_workflow(source_doc['items'][name]):
                if name != workflow or target_workflow not in (None, name):
                    conflicts.append(name)
                    continue
            if now == old and new is not None and (now is None or name == workflow):
                additions.append(name)
            else:
                conflicts.append(name)
        incoming_inputs = source_row['model_inputs_ref']
        target_inputs = target_row['model_inputs_ref']
        if (target != record['base_revision'] and incoming_inputs and target_inputs and incoming_inputs != target_inputs
                and model_files([source_doc['items'][name] for name in additions])):
            source_tables = self._revision_inputs(project, source_row)['soap']
            target_tables = self._revision_inputs(project, target_row)['soap']
            if source_tables and target_tables:
                conflicts.append('Таблицы SOAP')
        return changed, additions, conflicts, source_row, source_doc, target_snapshot

    def propose(self, project, actor, *, branch, revision, title, request_key):
        if (not isinstance(title, str) or not title.strip() or len(title) > 256 or not isinstance(request_key, str)
                or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise PlannerError('REVIEW_REQUEST_INVALID', 'Нужны название предложения и ключ запроса')
        identity = digest([project, actor, request_key])[:32]
        with self.database.transaction(write=True) as connection:
            _, access = self._access(connection, project, actor, lock=True)
            require(access, 'edit')
            existing = connection.execute(select(reviews).where(reviews.c.id == identity)).mappings().first()
            if existing:
                if (branch, revision, title) != (existing['source_branch'], existing['source_revision'], existing['title']):
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ относится к другому предложению')
                return _visible(existing)
            own_branch = self._branch(connection, project, branch)
            if own_branch['owner'] != actor or own_branch['protected']:
                raise PlannerError('BRANCH_PROTECTED', 'Предложение создаёт автор рабочей ветви')
            if own_branch['head_revision'] != revision:
                raise PlannerError('REVISION_CONFLICT', 'Рабочая ветвь изменилась')
            main = self._branch(connection, project, 'main')['head_revision']
            incoming, current = _ancestors(project, revision, 'incoming'), _ancestors(project, main, 'current_main')
            base = connection.execute(select(incoming.c.id).join(current, current.c.id == incoming.c.id)
                .order_by(incoming.c.depth).limit(1)).scalar_one_or_none()
            if base is None:
                raise PlannerError('REVIEW_CONFLICT', 'Ветви не имеют общего предка')
            row = {'id': identity, 'project_id': project, 'author': actor, 'source_branch': branch,
                   'source_revision': revision, 'base_revision': base, 'title': title, 'created_at': datetime.now(UTC).isoformat(),
                   'status': 'OPEN', 'target_revision': main}
            changed, *_ = self._review_changes(connection, row, access, main)
            if not changed:
                raise PlannerError('REVIEW_EMPTY', 'В выбранной версии нет предметных изменений')
            connection.execute(insert(reviews).values(**row))
            append_event(connection, project, 'review.changed')
            return _visible(connection.execute(select(reviews).where(reviews.c.id == identity)).mappings().one())

    def review_preview(self, project, actor, identity):
        with self.database.transaction() as connection:
            project_row, access = self._access(connection, project, actor)
            require(access, 'read')
            row = self._review_row(connection, project, identity, actor, project_row['owner'])
            target = self._branch(connection, project, 'main')['head_revision']
            author_access = self._access(connection, project, row['author'])[1]
            changed, additions, conflicts, *_ = self._review_changes(connection, row, author_access, target)
            return {'review': _visible(row), 'target': target, 'changed': changed, 'additions': additions, 'conflicts': conflicts}

    def decide_review(self, project, actor, identity, *, action, expected_target, note=''):
        if action not in ('accept', 'return') or not isinstance(note, str) or len(note) > 2000 or not isinstance(expected_target, str):
            raise PlannerError('REVIEW_DECISION_INVALID', 'Нужны решение, ожидаемая ревизия main и пояснение до 2000 символов')
        decision = digest([action, expected_target, note])
        with self.store.lock(project), self.database.transaction(write=True) as connection:
            record, _ = self._access(connection, project, actor, lock=True)
            if actor != record['owner']:
                raise PlannerError('PROJECT_FORBIDDEN', 'Решение принимает владелец проекта')
            row = self._review_row(connection, project, identity, actor, record['owner'])
            if row['status'] != 'OPEN':
                if row['decision_hash'] == decision:
                    return _visible(row)
                raise PlannerError('REVIEW_CLOSED', 'Предложение уже рассмотрено')
            main = self._branch(connection, project, 'main')['head_revision']
            accepted = None
            if action == 'accept':
                if main != expected_target:
                    raise PlannerError('REVISION_CONFLICT', 'Общая ветвь изменилась. Обновите сравнение.')
                _, author_access = self._access(connection, project, row['author'])
                require(author_access, 'edit')
                _, additions, conflicts, source_row, source_doc, target = self._review_changes(connection, row, author_access, main)
                if conflicts:
                    raise PlannerError('REVIEW_CONFLICT', 'У объектов разные принятые версии', objects=conflicts)
                if main == row['base_revision']:
                    accepted = row['source_revision']
                elif not additions:
                    accepted = main
                else:
                    accepted = self._merge_additions(connection, project, row, target, main, additions, source_doc, source_row)
                connection.execute(update(branches).where(branches.c.project_id == project, branches.c.id == 'main').values(head_revision=accepted))
                append_event(connection, project, 'revision.changed', 'main', accepted)
            connection.execute(update(reviews).where(reviews.c.id == identity).values(status='ACCEPTED' if action == 'accept' else 'RETURNED',
                reviewer=actor, result_revision=accepted, target_revision=main, decided_at=datetime.now(UTC).isoformat(),
                decision_note=note, decision_hash=decision))
            append_event(connection, project, 'review.changed')
            return _visible(connection.execute(select(reviews).where(reviews.c.id == identity)).mappings().one())

    def _merge_additions(self, connection, project, review, target, parent_id, additions, source_doc, source_row):
        # Replay the accepted configurations and retain their code/origin sidecars.
        before = target.to_dict()
        active_workflow = self._active_workflow(connection, source_row, source_doc)
        revised_workflow = active_workflow if active_workflow in additions and active_workflow in before['items'] else None
        import uuid
        path = self.store.project_path(project) / 'runs' / ('review-' + uuid.uuid4().hex) / 'journal.json'
        with MissionPlanner(target, plugins=self.plugins, artifact_store=self.store, journal_path=path) as planner:
            for name in additions:
                proposal = source_doc['items'][name]
                response = planner.configure(target, entity=proposal, raise_on_error=False,
                                             **({'workflow_revision': True} if name == revised_workflow else {}))
                if not response.ok or digest(target.get_item(name)) != digest(proposal):
                    raise PlannerError('REVIEW_CONFLICT', 'Изменение требует новой версии конфигурации', objects=[name])
        validate_publications(target, previous=before, revised_workflow=revised_workflow)
        def inherited(column):
            refs = json.loads(source_row[column])
            return {name: json.loads(self.store.read_artifact(project, ArtifactRef.from_dict(refs[name])))
                    for name in additions if name in refs}
        journal = self.store.put_artifact_file(project, path, role='revision-journal')
        inputs = self._revision_inputs(project, self._revision(connection, project, parent_id))
        if model_files([source_doc['items'][name] for name in additions]):
            incoming = self._revision_inputs(project, source_row)
            if incoming and incoming.get('soap'):
                inputs = incoming
        sources = inherited('source_refs')
        revision = self._publish(connection, target, review['author'], parent_id=parent_id, journal_ref=journal,
            source_documents=sources.values(), prepared_documents=inherited('prepared_refs'),
            model_inputs=inputs or {})
        if active_workflow in sources:
            append_event(connection, project, 'graph.changed', 'main', revision, entity_ref=encode(('items', active_workflow)),
                         payload={'source_hash': sources[active_workflow]['source_hash']})
        return revision
