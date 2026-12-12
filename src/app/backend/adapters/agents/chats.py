"""Bounded private conversation history; the existing queue owns every scientific run."""

import json
import re
import time
from uuid import uuid4

from sqlalchemy import func, insert, select, update

from aps_app.adapters.agents.tools import TOOLS, session_tools
from aps_app.db.schema import agent_chats
from aps_app.projects.access import contains, require
from planner.errors import PlannerError
from planner.domain.content import digest, json_bytes

MAX_TURNS = 16
TURN_SECONDS = 45
MAX_CALLS = 4


class Chats:
    def __init__(self, projects, clock=time.time):
        self.projects, self.db, self.clock = projects, projects.database, clock

    @staticmethod
    def creation(project, actor, branch, profile_id, model, model_digest, scopes, key, tool_names=None):
        if (not isinstance(scopes, list) or any(not isinstance(s, str) for s in scopes)
                or not {'read'} <= set(scopes) <= TOOLS.keys() or not isinstance(key, str)
                or not re.fullmatch('[a-zA-Z0-9_.:-]{1,80}', key)):
            raise PlannerError('AGENT_SETTINGS_INVALID', 'Нужны права диалога и устойчивый ключ создания')
        intent = [branch, profile_id, model, model_digest, sorted(set(scopes))]
        if tool_names is not None:
            intent.append(session_tools(scopes, tool_names))
        return digest([project, actor, key])[:32], digest(intent)

    def existing(self, project, actor, identity, fingerprint):
        with self.db.transaction() as connection:
            try:
                row, _ = self._row(connection, project, actor, identity)
            except PlannerError as error:
                if error.code == '0013_AGENT_CHAT_NOT_FOUND':
                    return None
                raise
            chat = self.describe(row)
            if chat['settings']['creation_hash'] != fingerprint:
                raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другому диалогу')
            return chat

    def create(self, project, actor, branch, profile, model, scopes, key, tool_names=None):
        identifier, fingerprint = self.creation(project, actor, branch, profile.id, model['name'], model['digest'], scopes, key, tool_names)
        with self.db.transaction(write=True) as connection:
            _, access = self.projects._access(connection, project, actor, lock=True)
            for scope in scopes:
                require(access, scope)
            self.projects._branch(connection, project, branch)
            settings = {'profile': profile.public(), 'model': model, 'scopes': sorted(set(scopes)),
                        'read_paths': access['read_paths'], 'creation_hash': fingerprint, 'tool_names': session_tools(scopes, tool_names)}
            previous = connection.execute(select(agent_chats).where(agent_chats.c.id == identifier)).mappings().first()
            if previous is not None:
                if json.loads(previous['settings'])['creation_hash'] != fingerprint:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другому диалогу')
                previous, _ = self._row(connection, project, actor, identifier)
                return self.describe(previous)
            now = self.clock()
            count = connection.execute(select(func.count()).select_from(agent_chats).where(
                agent_chats.c.project_id == project, agent_chats.c.user_id == actor, agent_chats.c.expires > now)).scalar_one()
            if count >= 8:
                raise PlannerError('AGENT_SESSION_LIMIT', 'Закройте один из восьми открытых диалогов проекта')
            row = {'id': identifier, 'project_id': project, 'user_id': actor, 'branch_id': branch,
                   'settings': json_bytes(settings).decode(), 'turns': '[]', 'version': 1, 'created_at': now, 'expires': now + 3600}
            connection.execute(insert(agent_chats).values(**row))
            return self.describe(row)

    def _row(self, connection, project, actor, identity, *, write=False):
        _, access = self.projects._access(connection, project, actor, lock=write)
        row = connection.execute(select(agent_chats).where(agent_chats.c.id == identity,
            agent_chats.c.project_id == project, agent_chats.c.user_id == actor)).mappings().first()
        if row is None:
            raise PlannerError('AGENT_CHAT_NOT_FOUND', 'Личный диалог не найден')
        if not all(contains(access['read_paths'], path) for path in json.loads(row['settings'])['read_paths']):
            raise PlannerError('PROJECT_FORBIDDEN', 'Права чтения прежнего контекста изменились')
        return row, access

    def describe(self, row):
        return {key: row[key] for key in ('id', 'project_id', 'branch_id', 'version', 'created_at', 'expires')} | {
            'settings': json.loads(row['settings']), 'turns': json.loads(row['turns']),
            'limits': {'max_turns': MAX_TURNS, 'tool_calls_per_turn': MAX_CALLS, 'wall_time_s': TURN_SECONDS}}

    def list(self, project, actor, branch):
        with self.db.transaction() as connection:
            _, access = self.projects._access(connection, project, actor)
            self.projects._branch(connection, project, branch)
            rows = connection.execute(select(agent_chats.c.id, agent_chats.c.expires, agent_chats.c.settings).where(
                agent_chats.c.project_id == project, agent_chats.c.user_id == actor, agent_chats.c.branch_id == branch)
                .order_by(agent_chats.c.created_at.desc()).limit(50)).mappings()
            return [{'id': row['id'], 'expires': row['expires'], 'model': settings['model']['name'],
                     'profile': settings['profile']['label']} for row in rows for settings in [json.loads(row['settings'])]
                    if all(contains(access['read_paths'], path) for path in settings['read_paths'])]

    def _write(self, connection, row, turns):
        version = row['version'] + 1
        connection.execute(update(agent_chats).where(agent_chats.c.id == row['id']).values(
            turns=json_bytes(turns).decode(), version=version))
        return version

    def _recover(self, connection, row):
        chat = self.describe(row)
        if chat['turns']:
            last = chat['turns'][-1]
            if last['status'] == 'RUNNING' and last['deadline'] <= self.clock():
                last.update(status='INTERRUPTED', error='0018_AGENT_DEADLINE', finished=self.clock())
                chat['version'] = self._write(connection, row, chat['turns'])
        return chat

    def read(self, project, actor, identity):
        # Read-only polling does not normally take a project write lock.
        with self.db.transaction() as connection:
            row, _ = self._row(connection, project, actor, identity)
            chat = self.describe(row)
        if chat['turns'] and chat['turns'][-1]['status'] == 'RUNNING' and chat['turns'][-1]['deadline'] <= self.clock():
            with self.db.transaction(write=True) as connection:
                row, _ = self._row(connection, project, actor, identity, write=True)
                chat = self._recover(connection, row)
        return chat

    def begin(self, project, actor, identity, *, version, key, prompt, context):
        if (not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 4096
                or type(version) is not int or not isinstance(key, str) or not re.fullmatch('[a-zA-Z0-9_.:-]{1,80}', key)
                or not isinstance(context, dict) or len(json_bytes(context)) > 8192):
            raise PlannerError('AGENT_TURN_INVALID', 'Нужен вопрос до 4 KiB, контекст до 8 KiB, версия и ключ')
        fingerprint = digest([version, prompt, context])
        with self.db.transaction(write=True) as connection:
            row, access = self._row(connection, project, actor, identity, write=True)
            chat = self._recover(connection, row)
            for previous in chat['turns']:
                if previous['request_key'] == key:
                    if previous['request_hash'] != fingerprint:
                        raise PlannerError('IDEMPOTENCY_CONFLICT', 'Ключ уже относится к другому вопросу')
                    return chat, False
            for scope in chat['settings']['scopes']:
                require(access, scope)
            if self.clock() >= chat['expires'] or len(chat['turns']) >= MAX_TURNS:
                raise PlannerError('AGENT_SESSION_LIMIT', 'Срок или бюджет вопросов исчерпан')
            if chat['version'] != version or chat['turns'] and chat['turns'][-1]['status'] == 'RUNNING':
                raise PlannerError('AGENT_CONFLICT', 'Состояние диалога изменилось')
            branch = self.projects._branch(connection, project, chat['branch_id'])
            if (context.get('project_id') != project or context.get('branch_id') != chat['branch_id']
                    or context.get('revision') != branch['head_revision'] or context.get('space') not in {'constructor', 'code', 'knowledge'}):
                raise PlannerError('AGENT_CONTEXT_STALE', 'Контекст должен указывать открытую ветвь и актуальную ревизию')
            now = self.clock()
            chat['turns'].append({'id': uuid4().hex, 'request_key': key, 'request_hash': fingerprint, 'prompt': prompt,
                'context': context, 'status': 'RUNNING', 'started': now, 'deadline': min(now + TURN_SECONDS, chat['expires']),
                'tools': [], 'usage': [], 'answer': None, 'error': None})
            chat['version'] = self._write(connection, row, chat['turns'])
            return chat, True

    def progress(self, project, actor, identity, turn, changes):
        with self.db.transaction(write=True) as connection:
            row, access = self._row(connection, project, actor, identity, write=True)
            chat = self._recover(connection, row)
            last = chat['turns'][-1] if chat['turns'] else None
            if last is None or last['id'] != turn or last['status'] != 'RUNNING':
                raise PlannerError('AGENT_TURN_STOPPED', 'Обработка этого вопроса завершена или отменена')
            for scope in chat['settings']['scopes']:
                require(access, scope)
            if changes:
                last.update(changes)
                chat['version'] = self._write(connection, row, chat['turns'])
            return chat

    def cancel(self, project, actor, identity, turn):
        with self.db.transaction(write=True) as connection:
            row, _ = self._row(connection, project, actor, identity, write=True)
            chat = self._recover(connection, row)
            last = next((value for value in chat['turns'] if value['id'] == turn), None)
            if last is None:
                raise PlannerError('AGENT_TURN_NOT_FOUND', 'Вопрос не найден в этом диалоге')
            if last['status'] == 'RUNNING':
                last.update(status='CANCELLED', finished=self.clock())
                chat['version'] = self._write(connection, row, chat['turns'])
            return chat

    def close(self, project, actor, identity):
        with self.db.transaction(write=True) as connection:
            row, _ = self._row(connection, project, actor, identity, write=True)
            chat = self.describe(row)
            now = self.clock()
            if chat['expires'] > now:
                if chat['turns'] and chat['turns'][-1]['status'] == 'RUNNING':
                    chat['turns'][-1].update(status='CANCELLED', finished=now)
                chat['version'] = self._write(connection, row, chat['turns'])
                connection.execute(update(agent_chats).where(agent_chats.c.id == identity).values(expires=now))
                chat['expires'] = now
            return chat
