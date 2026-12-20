"""Administrative views of session and revision metadata, without project contents."""

import re
from collections import defaultdict
from datetime import datetime

from sqlalchemy import and_, delete, func, insert, or_, select

from aps_app.db.schema import (
    accounts, auth_sessions, events, members, project_forks, projects, reviews, revisions, session_projects,
)
from planner.errors import PlannerError


def presence(auth, user, tab, project_id):
    if (not isinstance(tab, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', tab)
            or project_id is not None and (not isinstance(project_id, str) or not 1 <= len(project_id) <= 128)):
        raise PlannerError('MONITOR_TAB_INVALID', 'Проверьте вкладку и проект')
    now = auth.clock()
    session = user['session_hash']
    with auth.database.transaction(write=True) as db:
        if not db.scalar(select(auth_sessions.c.token_hash).where(
                auth_sessions.c.token_hash == session).with_for_update()):
            raise PlannerError('AUTH_REQUIRED', 'Сеанс завершён')
        scope = session_projects.c.session == session
        db.execute(delete(session_projects).where(scope, or_(
            session_projects.c.tab == tab, session_projects.c.expires <= now)))
        if project_id is None:
            return
        if not db.scalar(select(members.c.project_id).join(projects, projects.c.id == members.c.project_id).where(
                projects.c.ready == 1, members.c.user_id == user['user_id'], members.c.project_id == project_id)):
            raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
        if db.scalar(select(func.count()).select_from(session_projects).where(scope)) >= 64:
            raise PlannerError('MONITOR_TAB_LIMIT', 'Закройте лишние вкладки проекта')
        db.execute(insert(session_projects).values(session=session, tab=tab, project_id=project_id, expires=now + 90))


def overview(auth):
    now = auth.clock()
    active = select(auth_sessions.c.token_hash, auth_sessions.c.account_id).join(
        accounts, auth_sessions.c.account_id == accounts.c.id).where(
            accounts.c.active == 1, accounts.c.deleted == 0, accounts.c.auth_epoch == auth_sessions.c.auth_epoch,
            auth_sessions.c.expires > now, auth_sessions.c.accessed >= now - auth.idle_seconds).cte('active_sessions')
    with auth.database.transaction() as db:
        counts = dict(db.execute(select(active.c.account_id, func.count()).group_by(active.c.account_id)).all())
        opened = defaultdict(list)
        for user, project_id in db.execute(select(active.c.account_id, session_projects.c.project_id)
                .join(session_projects, session_projects.c.session == active.c.token_hash)
                .join(members, and_(members.c.user_id == active.c.account_id, members.c.project_id == session_projects.c.project_id))
                .where(session_projects.c.expires > now).distinct().order_by(session_projects.c.project_id)):
            opened[user].append(project_id)
        users = [dict(user_id=row.id, username=row.username, role=row.role, created=row.created,
                      active=bool(row.active), deleted=bool(row.deleted),
                      sessions=counts.get(row.id, 0), open_projects=opened[row.id])
                 for row in db.execute(select(accounts.c.id, accounts.c.username, accounts.c.role,
                    accounts.c.created, accounts.c.active, accounts.c.deleted).order_by(accounts.c.username))]
        project_rows = db.execute(select(projects.c.id, projects.c.title, projects.c.owner, project_forks.c.source,
                                         revisions.c.created_at)
            .join(revisions, and_(revisions.c.project_id == projects.c.id, revisions.c.parent_id.is_(None)))
            .outerjoin(project_forks, project_forks.c.target == projects.c.id)
            .where(projects.c.ready == 1).order_by(revisions.c.created_at.desc(), projects.c.id))
        listed = [dict(id=row.id, title=row.title, owner=row.owner, source_project=row.source,
                       created=datetime.fromisoformat(row.created_at).timestamp()) for row in project_rows]
    return dict(signed_in=len(counts), users=users, projects=listed)


def project_history(auth, project, offset):
    if not 0 <= offset < 2**31:
        raise PlannerError('PAGE_INVALID', 'Проверьте смещение страницы')
    with auth.database.transaction() as db:
        if not db.scalar(select(projects.c.ready).where(projects.c.id == project)):
            raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден')
        fork = db.scalar(select(project_forks.c.revision).where(project_forks.c.target == project))
        page = db.execute(select(revisions.c.id, revisions.c.author, revisions.c.created_at, revisions.c.parent_id)
            .where(revisions.c.project_id == project)
            .order_by(revisions.c.created_at.desc(), revisions.c.id).offset(offset).limit(100)).all()
        ids = [row.id for row in page]
        workflows = set(db.scalars(select(events.c.revision).where(events.c.project_id == project,
            events.c.revision.in_(ids), events.c.kind == 'graph.changed')))
        merged = set(db.scalars(select(reviews.c.result_revision).where(reviews.c.project_id == project,
            reviews.c.result_revision.in_(ids))))

    def action(row):
        if row.id == fork:
            return 'Создана копия проекта'
        if row.parent_id is None:
            return 'Создан проект'
        if row.id in merged:
            return 'Приняты изменения в основную ветвь'
        return 'Изменена схема вычислений' if row.id in workflows else 'Изменены параметры'

    return [dict(author=row.author, action=action(row), created=datetime.fromisoformat(row.created_at).timestamp())
            for row in page]
