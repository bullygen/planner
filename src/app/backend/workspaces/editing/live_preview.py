"""Private, expiring previews for already open workspaces. No commits or project events."""

from contextlib import contextmanager, closing
import json
import re
import sqlite3
from threading import Lock, Timer
import time

from sqlalchemy import func, select

from aps_app.db.schema import events, workspaces
from aps_app.workspaces.editing.live_projection import board_projection, editor_files, editor_projection
from aps_app.projects.code.storage import source_identity
from planner.errors import PlannerError, error_code

TTL = 45
CONTEXT = ('graph_name', 'base_revision', 'head_commit')
SIDES = {'board': 'editor', 'editor': 'board'}
METADATA = 'graph_name, base_revision, head_commit, access_epoch, cursor, status, client_id, seq'


def receipt(row, payload=None):
    summary = {key:row[key] for key in ('cursor', 'status', 'client_id', 'seq', *CONTEXT)}
    if row['status'] == 'incomplete':
        summary.update(payload if payload is not None else json.loads(row['payload']))
    return summary


class LivePreviews:
    def __init__(self, service):
        self.service = service
        self.directory = service.projects.store.root / 'services/workspaces/live-preview'
        self._timer_lock = Lock()
        self._timer_pending = False
        if (self.directory / 'preview.sqlite').is_file():
            self.schedule_expiry(1)

    @contextmanager
    def cache(self):
        # A cache shared by the web processes on this installation, outside every
        # project and Git export. Its entries are expendable on restart or removal.
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.directory / 'preview.sqlite', timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA secure_delete=ON')
            db.execute('''CREATE TABLE IF NOT EXISTS previews (
                workspace TEXT, side TEXT, graph_name TEXT, base_revision TEXT, head_commit TEXT,
                access_epoch INTEGER, cursor INTEGER, status TEXT, client_id TEXT, seq INTEGER,
                payload TEXT, expires REAL, PRIMARY KEY(workspace, side))''')
            db.execute('BEGIN IMMEDIATE')
            now = time.time()
            db.execute("UPDATE previews SET status='clear', cursor=max(cursor+1,?), payload=NULL "
                       "WHERE status!='clear' AND expires<=?", (int(now*1_000_000), now))
            yield db

    def schedule_expiry(self, delay):
        # Remove the private text even if both windows disappear without closing.
        with self._timer_lock:
            if self._timer_pending:
                return
            self._timer_pending = True
            timer = Timer(max(1, delay), self.expire)
            timer.daemon = True
            timer.start()

    def expire(self):
        with self._timer_lock:
            self._timer_pending = False
        if not (self.directory / 'preview.sqlite').is_file():
            return
        with self.cache() as db:
            deadline = db.execute("SELECT min(expires) FROM previews WHERE status!='clear'").fetchone()[0]
        if deadline is not None:
            self.schedule_expiry(deadline-time.time())

    def reset(self, workspace):
        if self.directory.is_dir():
            with self.cache() as db:
                db.execute("UPDATE previews SET status='clear', cursor=max(cursor+1,?), payload=NULL "
                           "WHERE workspace=? AND status!='clear'", (time.time_ns()//1000, workspace))

    def discover(self, project, branch, actor, graph_name):
        with self.service.database.transaction() as connection:
            self.service._access(connection, project, actor)
            current = self.service.projects._branch(connection, project, branch)
            query = select(workspaces).where(workspaces.c.project_id == project, workspaces.c.user_id == actor,
                workspaces.c.branch_id == branch, workspaces.c.graph_name == graph_name,
                workspaces.c.base_revision == current['head_revision'])
            row = connection.execute(query).mappings().first()
            if graph_name and row:
                return {'workspace_id':row['id'], **{key:row[key] for key in CONTEXT}}

    def accepted_graph(self, connection, row, revision):
        project, actor, graph = row['project_id'], row['user_id'], row['graph_name']
        old = self.service.projects._revision(connection, project, row['applied_revision'])
        new = self.service.projects._revision(connection, project, revision)
        before, after = json.loads(old['source_refs']), json.loads(new['source_refs'])
        base = source_identity(self.service._accepted_source(connection, project, actor, old['id'], graph))
        matches = []
        for name, ref in after.items():
            if before.get(name) == ref:
                continue
            doc = self.service._accepted_source(connection, project, actor, revision, name)
            for _ in range(64):
                parent = doc.get('source_parent')
                if not parent:
                    break
                if parent['object_name'] == graph and parent['identity'] == base:
                    matches.append(name)
                    break
                doc = self.service._accepted_source(connection, project, actor, parent['revision'], parent['object_name'])
                if source_identity(doc) != parent['identity']:
                    break
        if matches:
            return matches[0] if len(matches) == 1 else None
        snapshot = self.service.projects._snapshot(project, new)
        return graph if snapshot.get_item(graph) is not None else None

    def context(self, connection, project, actor, workspace, context, *, write=False, lock=False):
        row = self.service._access(connection, project, actor, workspace, capability='edit' if write else 'read', lock=lock)
        branch = self.service.projects._branch(connection, project, row['branch_id'])
        current = branch['head_revision']
        if not row['graph_name'] or current != row['base_revision'] or any(context[k] != row[k] for k in CONTEXT):
            details = {'current_revision':current}
            if row['graph_name'] == context['graph_name']:
                details['accepted_graph'] = (self.accepted_graph(connection, row, current) if
                    current != row['base_revision'] else row['graph_name'])
            raise PlannerError('WORKSPACE_CONFLICT', 'Изменилась основа графа. Обновите рабочую область.', **details)
        epoch = connection.execute(select(func.max(events.c.cursor)).where(
            events.c.project_id == project, events.c.kind == 'access.changed')).scalar() or 0
        return row, epoch

    @staticmethod
    def direction(side, client_id=None):
        if not isinstance(side, str) or side not in SIDES or (client_id is not None and
                (not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', client_id))):
            raise PlannerError('PREVIEW_WINDOW_UNKNOWN', 'Укажите окно конструктора или редактора')

    @staticmethod
    def active(db, workspace, side, epoch, row):
        select_item = f"SELECT {METADATA}, CASE WHEN status='incomplete' THEN payload END AS payload FROM previews WHERE workspace=? AND side=?"
        previous = db.execute(select_item, (workspace, side)).fetchone()
        if previous and all(previous[k] == row[k] for k in CONTEXT):
            if previous['access_epoch'] != epoch:
                db.execute("UPDATE previews SET status='clear', cursor=max(cursor+1,?), payload=NULL, access_epoch=? "
                           "WHERE workspace=? AND side=?", (time.time_ns()//1000,epoch,workspace,side))
                return db.execute(select_item, (workspace,side)).fetchone()
            return previous
        db.execute('DELETE FROM previews WHERE workspace=? AND side=?', (workspace, side))
        return None

    def read(self, project, actor, workspace, context, *, side, after, client_id=None):
        self.direction(side, client_id)
        if after < 0:
            raise PlannerError('PREVIEW_SEQUENCE_INVALID', 'Укажите номер последнего полученного изменения')
        with self.service.database.transaction() as connection:
            row, epoch = self.context(connection, project, actor, workspace, context)
            if not self.directory.is_dir():
                return None
            with self.cache() as db:
                if client_id:
                    # A browser tab shares its client ID across the two views of a private draft.
                    db.execute('UPDATE previews SET expires=? WHERE workspace=? AND client_id=? '
                               "AND access_epoch=? AND status!='clear' AND head_commit=?",
                               (time.time()+TTL, workspace, client_id, epoch, row['head_commit']))
                item = self.active(db, workspace, SIDES[side], epoch, row)
                if item and item['cursor'] > after:
                    if item['status'] != 'ready':
                        return receipt(item)
                    payload = db.execute('SELECT payload FROM previews WHERE workspace=? AND side=?',
                                         (workspace, SIDES[side])).fetchone()[0]
                    return {**receipt(item), **json.loads(payload)}

    @staticmethod
    def previous(item, client_id, seq):
        if item and item['client_id'] == client_id and item['seq'] >= seq:
            return receipt(item)
        if item and item['status'] != 'clear' and item['client_id'] != client_id:
            raise PlannerError('WORKSPACE_CONFLICT', 'Это предложение открыто в другом окне')

    def send(self, project, actor, workspace, body):
        side, client_id, seq = body['side'], body['client_id'], body['seq']
        self.direction(side, client_id)
        key = 'files' if side == 'editor' else 'board'
        if (not client_id or type(seq) is not int or not 1 <= seq < 2**53 or
                type(body.get('clear', False)) is not bool or set(body) - {*CONTEXT, 'side','client_id','seq',key,'clear'}):
            raise PlannerError('PREVIEW_SEQUENCE_INVALID', 'Проверьте номер и поля изменения')
        changes = body.get(key, {})
        if not isinstance(changes, dict) or (side == 'board' and set(changes) - {'graph','bindings','worlds','inputs'}):
            raise PlannerError('PREVIEW_FIELDS_INVALID', 'Проверьте поля предпросмотра')
        with self.service.database.transaction() as connection:
            row, epoch = self.context(connection, project, actor, workspace, body, write=True)
            with self.cache() as db:
                result = self.previous(self.active(db, workspace, side, epoch, row), client_id, seq)
                if result:
                    return result
            status, payload = 'clear', {}
            if changes and not body.get('clear'):
                revision = self.service.projects._revision(connection, project, row['base_revision'])
                snapshot = self.service.projects._snapshot(project, revision)
                edits = editor_files(self.service, row, changes) if side == 'editor' else None
                try:
                    if side == 'editor':
                        bindings = {}
                        if 'workflow.py' in edits and not self.service.describe(row)['project_manifest']:
                            bindings = self.service._accepted_source(connection, project, actor, revision['id'], row['graph_name']).get('bindings', {})
                        payload = editor_projection(self.service, row, edits, snapshot, bindings)
                    else:
                        bindings = (self.service.projects.read_bindings(project,row['branch_id'],actor,
                                    object_name=row['graph_name'],revision=revision['id'])['bindings']
                                    if 'bindings' in changes else {})
                        payload = board_projection(self.service, row, changes, snapshot, bindings)
                    status = 'ready'
                except PlannerError as error:
                    status = 'incomplete'
                    payload = {'code': error.code, 'message':error.message if error.symbol == 'WORKSPACE_CONFLICT' else
                               'Проверьте описание полей и связей графа или мира.'}
                except (ValueError, KeyError, TypeError, IndexError, AttributeError, SyntaxError, RecursionError):
                    status, payload = 'incomplete', {'code': error_code('WORKSPACE_PREVIEW_INCOMPLETE'),
                        'message':'Завершите описание графа или мира, чтобы обновить предпросмотр.'}
        with self.service.projects.store.lock(project), self.service.database.transaction(write=True) as connection:
            row, latest = self.context(connection, project, actor, workspace, body, write=True, lock=True)
            if epoch != latest:
                raise PlannerError('WORKSPACE_CONFLICT', 'Права проекта изменились. Откройте предпросмотр снова.')
            with self.cache() as db:
                item = self.active(db, workspace, side, latest, row)
                result = self.previous(item, client_id, seq)
                if result:
                    return result
                cursor = max(time.time_ns()//1000, item['cursor']+1 if item else 0)
                db.execute('INSERT OR REPLACE INTO previews VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                           (workspace,side,*[row[k] for k in CONTEXT],latest,cursor,status,client_id,seq,
                            json.dumps(payload,ensure_ascii=False), time.time()+TTL))
        if status != 'clear':
            self.schedule_expiry(TTL)
        return receipt({**row, 'cursor':cursor, 'seq':seq, 'status':status, 'client_id':client_id}, payload)
