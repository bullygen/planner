"""Resolve one authenticated request without any mutable project or branch selection."""

import re
from urllib.parse import urlencode
from uuid import uuid4

from aps_app.projects.access import require

from planner.errors import PlannerError

from .jobs import display
from .ledger import execute_once
from .references import invalid, page, ref, resolve
from .registry import COMMANDS, MUTATIONS, card, checked, example

DIRECT = {
    ('get_context', 'account'): 'search.projects', ('get_context', 'project'): 'get_context.branch',
    ('read', 'file'): 'read.file', ('read', 'document'): 'read.document', ('read', 'input'): 'read.input',
    ('read', 'operation'): 'read.catalogue', ('read', 'object'): 'read.object', ('read', 'workspace'): 'read.workspace',
    ('monitor', 'job'): 'monitor.job', ('monitor', 'branch'): 'monitor.jobs', ('monitor', 'project'): 'monitor.receipt',
    ('validate', 'workspace'): 'validate.workspace', ('cancel', 'job'): 'cancel.job',
    ('execute', 'workspace'): 'execute.trial', ('write', 'file'): 'write.replace', ('submit', 'branch'): 'submit.operation',
}
TYPES = {'limit': int, 'args': dict}
ALIASES = {'tutorials': 'docs', 'symbols': 'docs', 'plugins': 'catalogue', 'components': 'examples'}
ORIGINS = {'document': 'project', 'input': 'project', 'operation': 'project', 'object': 'branch'}
FULL = {'read.input', 'search.inputs', 'read.article_draft', 'write.workspace'}


def allowed(c, rule):
    return rule['permission'] in c.scopes and ('' in c.policy.get('read_paths', []) or
        rule['kind'] not in ('workspace', 'file', 'job') and rule['command'] + '.' + rule['mode'] not in FULL)


def select(c, op):
    current = re.sub(r'\.v[0-9]+$', '.v1', op)
    rule = c.operations.get(current)
    if not c.pid and current != 'search.projects.v1':
        raise PlannerError('MCP_PROJECT_REQUIRED', 'Выберите проект через get_context')
    if c.pid and current == 'search.projects.v1':
        raise PlannerError('TOKEN_SCOPE', 'Запросите список проектов с ключом аккаунта')
    if not rule:
        raise PlannerError('MCP_OPERATION_UNKNOWN', 'Найдите операцию через search')
    if not allowed(c, rule):
        raise PlannerError('TOKEN_SCOPE', 'Нет доступа к действию')
    if current != op:
        raise PlannerError('SCHEMA_STALE', 'Обновите описание операции', schema_ref=ref(c.pid, 'schema', current))
    return rule


def discover(c, raw):
    tokens = re.findall(r'[\w.]+', c.query.casefold())
    if not tokens or raw.get('args') or raw.get('op'):
        invalid('query', 'task or operation')
    matches = []
    for op, rule in c.operations.items():
        if not allowed(c, rule) or (rule['kind'] == 'account') != (not c.pid):
            continue
        if c.kind not in ('project', 'account') and rule['kind'] not in (c.kind, ORIGINS.get(c.kind), 'object'):
            continue
        text = rule['terms'] + ' ' + op
        score = sum(3 if word in text else int(len(word) > 4 and word[:5] in text) for word in tokens)
        if c.query.casefold() in (op, op[:-3], rule['mode']):
            score += 100
        if score:
            matches.append((-score, op))
    limit = min(raw.get('limit', 3), 5)
    result = []
    for _, op in sorted(matches)[c.offset:c.offset + limit]:
        rule = c.operations[op]
        result.append(dict(command=rule['command'], op=op, summary=rule['summary'], schema_ref=ref(c.pid, 'schema', op)))
    end = c.offset + limit
    return {'matches': result} if result else {'matches': [], 'hint': 'Уточните действие или объект'}, str(end) if end < len(matches) else None


class Call:
    def __init__(self, state, who, base, command):
        self.state, self.base, self.command = state, base, command
        self.projects, self.ws = state.project_service, state.workspaces
        self.operations, self.guard = state.mcp_operations, state.mcp_guard
        self.who, self.user = who, who['user_id']
        self.attribution = {k: who[k] for k in ('credential_id', 'agent_id')}
        self.trace = uuid4().hex
        self.pid = self.key = self.kind = self.op = ''

    def resolve(self, raw):
        self.raw = raw
        fields = COMMANDS[self.command][0].split()
        if (set(raw) - {k.rstrip('?') for k in fields} or any(k not in raw for k in fields if not k.endswith('?'))
                or any(type(v) is not TYPES.get(k, str) for k, v in raw.items())):
            invalid('command', COMMANDS[self.command][0])
        self.request_id = raw.get('request_id')
        if self.command in MUTATIONS and not re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}', self.request_id):
            raise PlannerError('REQUEST_KEY_INVALID', 'Передайте уникальный request_id до 80 символов')
        self.query, self.scope = raw.get('query', ''), raw.get('scope', '')
        if len(self.query) > 256 or not 1 <= raw.get('limit', 1) <= 98304:
            raise PlannerError('MCP_REQUEST_LIMIT', 'Проверьте длину строки поиска и размер страницы')
        source = raw.get('ref', ref(raw.get('project_id', self.who['project_id'])))
        self.source = source
        self.pid, self.kind, self.key, self.bound = resolve(source)
        if self.who['project_id'] and self.who['project_id'] != self.pid:
            raise PlannerError('TOKEN_SCOPE', 'Подключение ограничено одним проектом')
        self.scopes = set(self.who['scopes'])
        self.policy = {'capabilities': sorted(self.scopes)}
        if self.pid:
            with self.projects.database.transaction() as connection:
                _, access = self.projects._access(connection, self.pid, self.user)
                require(access, 'read')
                self.scopes.intersection_update(access['capabilities'])
                self.policy = access | dict(capabilities=sorted(self.scopes), write_paths=access['write_paths'] if 'edit' in self.scopes else [])
                if self.kind in ('workspace', 'file'):
                    self.workspace_branch = self.ws._access(connection, self.pid, self.user, self.key)['branch_id']
                elif self.kind in ('job', 'object', 'branch') and self.scope == 'operations':
                    if self.kind != 'job':
                        self.projects._branch(connection, self.pid, self.key)
            if self.kind == 'job' and self.scope == 'operations':
                self.projects.read_job(self.pid, self.key, self.user)
        elif (self.command not in ('get_context', 'search') and self.kind not in ('schema', 'details', 'example')
              or raw.get('branch_id') or raw.get('selection_id')):
            raise PlannerError('MCP_PROJECT_REQUIRED', 'Выберите проект через get_context')
        cursor, _, fragment = raw.get('cursor', '0').partition(':')
        if len(cursor) > 160 or fragment and not re.fullmatch(r'\d{1,10}', fragment):
            raise PlannerError('PAGE_INVALID', 'Используйте next_cursor из предыдущего ответа')
        self.offset = int(cursor) if re.fullmatch(r'[0-9]{1,10}', cursor) else 0
        if self.scope == 'operations':
            if not re.fullmatch(r'[0-9]{1,10}', cursor) or fragment:
                raise PlannerError('PAGE_INVALID', 'Используйте next_cursor из предыдущего ответа')
            return discover(self, raw)
        if self.kind in ('schema', 'details', 'example'):
            if self.command != 'read' or raw.keys() != {'ref'}:
                invalid('ref')
            rule = select(self, self.key)
            if self.kind == 'example':
                return example(self.key, rule, self.pid), None
            data = card(self.key, rule, detail=self.kind == 'details')
            data['example_ref'] = ref(self.pid, 'example', self.key)
            data['details_ref'] = ref(self.pid, 'details', self.key)
            return data, None
        args = raw.get('args', {}).copy()
        mode = DIRECT.get((self.command, self.kind))
        if self.command == 'search':
            if self.scope:
                mode = 'search.' + ALIASES.get(self.scope, self.scope)
                if raw.get('op', mode + '.v1') != mode + '.v1':
                    invalid('scope')
            elif not self.pid:
                mode = 'search.projects'
        elif self.command == 'get_context':
            args = {k: raw[k] for k in ('selection_id', 'branch_id') if k in raw}
        elif self.command == 'display':
            mode = 'display.link'
        self.op = raw.get('op', mode + '.v1' if mode else '')
        if not self.op:
            raise PlannerError('OPERATION_REQUIRED', 'Выберите операцию через search',
                               search={'scope': 'operations', 'ref': source, 'query': self.command})
        rule = self.rule = select(self, self.op)
        name = self.op[:-3]
        kind = rule['kind']
        effective = ORIGINS.get(self.kind, self.kind)
        if self.kind == 'workspace' and kind == 'file':
            effective = 'file'
        if self.command == 'get_context' and not self.pid:
            self.limit = 30
        elif self.command != rule['command'] or (kind != effective and self.command != 'display'):
            invalid('ref', kind, self.kind)
        if self.command != 'display':
            for field, value in self.bound.items():
                if field == 'expected_version':
                    continue
                if field in args and args[field] != value or field not in rule['fields']:
                    invalid(field)
                args[field] = value
        self.target = (self.pid, self.user, self.key) if self.kind in ('workspace', 'file') else (
            (self.pid, self.key, self.user) if effective in ('branch', 'job') else (self.pid, self.user))
        args = checked(rule['fields'], args)
        paging = rule['paging']
        self.limit = raw.get('limit', rule['page'])
        if paging in ('rows', 'after', 'revision') and self.limit > 100 or paging in ('text', 'json') and self.limit > 32768:
            raise PlannerError('PAGE_INVALID', 'Уменьшите размер страницы')
        if paging in ('after', 'revision'):
            if 'cursor' in raw:
                args[paging] = self.offset if name == 'read.events' else cursor
            args['limit'] = self.limit
        elif not re.fullmatch(r'[0-9]{1,10}', cursor):
            raise PlannerError('PAGE_INVALID', 'Используйте next_cursor из предыдущего ответа')
        elif paging in ('bytes', 'rows'):
            args.update(offset=self.offset, limit=self.limit)
        elif paging == 'json':
            if fragment:
                raise PlannerError('PAGE_INVALID', 'Используйте next_cursor из предыдущего ответа')
            fragment = self.offset
        if self.command in MUTATIONS:
            return execute_once(self, self.invoke, args), None
        data = self.invoke(args)
        if self.command in ('validate', 'display'):
            return data, None
        return page(data, rule, cursor if paging in ('after', 'revision') else self.offset, self.limit, int(fragment or 0))

    def invoke(self, args):
        name = self.op[:-3]
        handler = self.rule['handler']
        if self.rule['custom']:
            result = handler(self, **args)
        else:
            if self.request_id:
                args['request_key'] = self.request_id
            if self.command == 'submit':
                args['attribution'] = self.attribution
                self.guard(args.get('attributes', args.get('bindings')) or {})
            if name in ('write.workflow_apply', 'validate.workspace', 'write.preparation_preview', 'write.preparation_apply'):
                args['source_guard'] = self.guard
            if name in ('write.workflow_apply', 'validate.workspace', 'submit.workspace'):
                args['bindings'] = args['bindings'] or {}
            if name == 'read.analysis_inputs':
                args = {k: v or {} for k, v in args.items()}
            if name == 'query.schedule_export':
                args['changes'] = args['changes'] or []
            if name in ('read.merge_file', 'write.merge_apply'):
                args['merge_request' if name == 'write.merge_apply' else 'request_id'] = args.pop('merge_id')
            if name == 'read.preparation':
                args['request_id'] = args.pop('preview_id')
            if name == 'write.files':
                for path, text in args['changes'].items():
                    if text is None:
                        link = display(self, 'ide', path=path)
                        raise PlannerError('MCP_CONFIRMATION_REQUIRED', 'Удалите файл в IDE после подтверждения', url=link['url'])
            if name == 'write.branch':
                result = handler(self.pid, args['revision'], args['branch_id'], self.user, request_key=self.request_id)
            elif name == 'read.project_draft':
                result = handler(self.pid, args['draft_id'], self.user)
            elif name == 'validate.ports':
                result = handler(*self.target, {k: v for k, v in args.items() if v is not None})
            else:
                result = handler(*self.target, **args)
        if not isinstance(result, dict):
            return result
        if self.command in MUTATIONS and str(result.get('status', '')).lower() in ('invalid', 'conflict', 'rejected'):
            conflict = result['status'].lower() == 'conflict'
            code = result.get('error_code') or result.get('code') or 'INPUT_INVALID'
            raise PlannerError('REVISION_CONFLICT' if conflict else code, result.get('message') or 'Проверьте сохранённый черновик',
                    **{k: result[k] for k in ('request_id', 'draft_id', 'current_version', 'current_revision', 'current_commit') if k in result},
                    cause=code)
        if name == 'monitor.jobs' and len(result['runs']) == self.limit:
            result['next_offset'] = self.offset + self.limit
        if self.command == 'write':
            before = {k: v for k, v in args.items() if k in ('base_revision', 'version', 'base_commit', 'expected_version')}
            after = {k: v for k, v in result.items() if k in ('revision', 'version', 'workspace_version', 'code_commit', 'commit', 'status')}
            changes = {'before': before, 'after': after}
            affected = [result.get('workspace_ref', self.source)]
            if name in ('write.files', 'write.replace'):
                paths = set(args['changes'] if name == 'write.files' else [args['path']])
                paths.update(result.get('synchronized_files', ()))
                changes['files'] = {path: self.ws.read_file(*self.target, path, revision=result['code_commit'])['sha256']
                                  for path in sorted(paths)}
                affected = [ref(self.pid, 'workspace', self.key, 'file', path) for path in changes['files']]
            elif name == 'write.branch':
                affected = [ref(self.pid, 'branch', result['branch_id'])]
            elif name == 'write.project_copy':
                affected = [ref(result['project_id'])]
            elif name == 'write.article':
                affected = [ref(self.pid, 'document', 'project', result['commit'], args['path'])]
            elif name == 'write.input':
                affected = [ref(self.pid, 'input', result['reference']['sha256'])]
            result = result | {'diff': changes, 'affected': affected}
        if self.command in ('submit', 'execute'):
            link = urlencode(dict(project_id=self.pid, view='queue', run_id=result['job_id'],
                                branch_id=self.key if self.kind == 'branch' else self.workspace_branch, revision=result['revision']))
            result = result | dict(run_id=result['job_id'], snapshot_id=result['revision'], run_ref=ref(self.pid, 'job', result['job_id']),
                                  queue_url=self.base + '/workbench/#' + link)
        if self.kind == 'job' and 'version' in result:
            result = result | dict(run_ref=ref(self.pid, 'job', self.key, 'version', result['version']))
        if name in ('monitor.jobs', 'monitor.workspace_jobs', 'search.branches'):
            for field in ('runs', 'jobs', 'branches'):
                for row in result.get(field, []):
                    row['ref'] = ref(self.pid, 'branch' if field == 'branches' else 'job', row['id'])
        return result
