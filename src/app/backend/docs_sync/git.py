"""Small Git CLI adapter with no worktree, user commands, hooks or host paths."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from planner.errors import PlannerError

REF = 'refs/heads/docs'
MAX_TEXT = 1024**2


def article_path(value):
    if (not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9/_-]{0,180}\.md', value)
            or any(part in {'', '.', '..'} for part in value.split('/'))):
        raise PlannerError('DOC_PATH_INVALID', 'Нужно имя статьи вида instruments/antenna.md')
    return 'articles/' + value


def commit_id(value):
    if value is not None and (not isinstance(value, str) or not re.fullmatch('[a-f0-9]{40}', value)):
        raise PlannerError('DOC_REVISION_INVALID', 'Нужен полный Git commit либо null для новой книги')
    return value


class GitBook:
    def __init__(self, directory):
        self.directory = Path(directory)

    def command(self, *arguments, input=None, env=None, allowed=(0,), network=False, local=False):
        environment = {key: value for key, value in os.environ.items() if key in {'PATH', 'LANG', 'LC_ALL', 'TMPDIR'}}
        environment.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM='1',
            GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0', GIT_LITERAL_PATHSPECS='1',
            GIT_AUTHOR_NAME='APS', GIT_AUTHOR_EMAIL='service@aps.invalid',
            GIT_COMMITTER_NAME='APS documentation', GIT_COMMITTER_EMAIL='service@aps.invalid')
        if network:
            # Only the dedicated sync process inherits an administrator's auth
            # helper/SSH agent. Neither the API nor job bundles receive it.
            for name in ('HOME', 'SSH_AUTH_SOCK', 'GIT_ASKPASS'):
                if name in os.environ:
                    environment[name] = os.environ[name]
            environment['GIT_SSH_COMMAND'] = 'ssh -oBatchMode=yes -oConnectTimeout=5'
        environment.update(env or {})
        # Do not propagate a hooksPath override to a local receive-pack server:
        # that would bypass its protection hooks. Push disables only pre-push.
        command = ['git', '--git-dir=' + str(self.directory),
            *([] if network else ['-c', 'core.hooksPath=' + os.devnull]),
            '-c', 'core.attributesFile=' + os.devnull, '-c', 'core.fsmonitor=false', '-c', 'gc.auto=0',
            '-c', 'protocol.ext.allow=never', '-c', 'protocol.file.allow=' + ('always' if local else 'never'), *arguments]
        try:
            result = subprocess.run(command, input=input, capture_output=True, env=environment, timeout=12, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PlannerError('DOC_GIT_UNAVAILABLE', 'Git не подтвердил операцию; текст сохранён в черновике') from error
        if len(result.stdout) > 4 * MAX_TEXT:
            raise PlannerError('DOC_LIMIT', 'Ответ Git превышает допустимый размер')
        if result.returncode not in allowed:
            raise PlannerError('DOC_GIT_REJECTED', 'Git отклонил операцию', command=arguments[0], exit_code=result.returncode)
        return result.returncode, result.stdout.decode('utf-8')

    def initialize(self):
        if self.directory.exists():
            if self.directory.is_symlink() or not (self.directory / 'HEAD').is_file():
                raise PlannerError('DOC_REPOSITORY_INVALID', 'Некорректное хранилище статей')
            return
        self.directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.command('init', '--bare', '--object-format=sha1', '--initial-branch=docs', str(self.directory))
        self.directory.chmod(0o700)

    def head(self):
        if not self.directory.exists():
            return None
        code, value = self.command('rev-parse', '--verify', REF, allowed=(0, 128))
        return commit_id(value.strip()) if code == 0 else None

    def contains(self, ancestor, head):
        if ancestor == head:
            return True
        if not ancestor or not head:
            return False
        commit_id(ancestor)
        commit_id(head)
        return self.command('merge-base', '--is-ancestor', ancestor, head, allowed=(0, 1, 128))[0] == 0

    def read(self, path, revision):
        commit_id(revision)
        if revision is None:
            return ''
        code, value = self.command('show', revision + ':' + path, allowed=(0, 128))
        return value if code == 0 else ''

    def pages(self, revision):
        if not revision:
            return []
        _, value = self.command('ls-tree', '-r', '--name-only', '-z', commit_id(revision), '--', 'articles/')
        result = []
        for item in value.split('\0'):
            if item.startswith('articles/'):
                relative = item.removeprefix('articles/')
                if article_path(relative) != item:
                    raise PlannerError('DOC_PATH_INVALID', 'В Git обнаружен неизвестный путь')
                result.append(relative)
        return result

    def search(self, revision, query):
        if not revision:
            return []
        if not isinstance(query, str) or len(query) > 256 or '\0' in query:
            raise PlannerError('DOC_INPUT_INVALID', 'Поиск ограничен 256 символами')
        _, value = self.command('grep', '-l', '-F', '-i', '--no-textconv', '-e', query,
            commit_id(revision), '--', 'articles/', allowed=(0, 1))
        prefix = revision + ':articles/'
        return [line.removeprefix(prefix) for line in value.splitlines() if line.startswith(prefix)]

    def article_versions(self, path, revision, *, offset, limit):
        article_path(path)
        if not revision:
            return []
        # Every local publication names its article in the commit title. This
        # includes versions that changed only the link in .aps/subjects.json.
        pattern = '^docs: ' + re.escape(path) + '$'
        _, log = self.command('log', '--first-parent', '--extended-regexp', '--grep=' + pattern,
            '--format=%H%x00%at%x00%an', '-z', '--skip=' + str(offset), '--max-count=' + str(limit),
            commit_id(revision), '--')
        fields = log.removesuffix('\0').split('\0') if log else []
        versions = []
        for index in range(0, len(fields), 3):
            sha, timestamp, author = fields[index:index + 3]
            versions.append({'commit': commit_id(sha), 'created_at': int(timestamp), 'author': author})
        return versions

    def prepare(self, *, path, markdown, base, actor, request_id, subject):
        """Create immutable objects; moving the visible ref is a separate CAS."""
        self.initialize()
        index = json.loads(self.read('.aps/subjects.json', base) or '{}')
        index[path] = subject
        changes = {article_path(path): markdown, '.aps/subjects.json': json.dumps(index, ensure_ascii=False, sort_keys=True)}
        message = f'docs: {path}\n\nAPS-Request: {request_id}\nAPS-User: {actor}\nAPS-Base: {base or "none"}\n'
        return self.commit_files(changes, base=base, actor=actor, message=message)

    def commit_files(self, changes, *, base, actor, message):
        """Write immutable objects in a private index, deleting old paths before adding files."""
        with tempfile.TemporaryDirectory(prefix='aps-index-', dir=self.directory.parent) as directory:
            environment = {'GIT_INDEX_FILE': str(Path(directory) / 'index'),
                'GIT_AUTHOR_NAME': actor, 'GIT_AUTHOR_EMAIL': actor.replace(':', '-') + '@aps.invalid'}
            self.command('read-tree', *([commit_id(base)] if base else ['--empty']), env=environment)
            ordered = sorted(changes.items(), key=lambda item: (item[1] is not None, item[0]))
            for name, value in ordered:
                if value is None:
                    self.command('update-index', '-z', '--index-info',
                        input=('0 ' + '0' * 40 + '\t' + name + '\0').encode(), env=environment)
                else:
                    _, blob = self.command('hash-object', '-w', '--stdin', input=value.encode())
                    self.command('update-index', '--add', '--cacheinfo', '100644', blob.strip(), name, env=environment)
            _, tree = self.command('write-tree', env=environment)
            _, commit = self.command('commit-tree', tree.strip(), *(['-p', base] if base else []), input=message.encode(), env=environment)
            return commit_id(commit.strip())

    def publish(self, commit, expected):
        self.command('update-ref', REF, commit_id(commit), commit_id(expected) or '0' * 40)
