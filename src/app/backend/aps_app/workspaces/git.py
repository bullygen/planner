"""Immutable ordinary Git objects; the control plane never checks out user code."""

import tempfile
from pathlib import Path, PurePosixPath

from aps_app.docs_sync.git import GitBook, commit_id
from planner.errors import PlannerError

MAX_FILE = 512 * 1024
MAX_FILES = 128
MAX_TREE = 8 * 1024**2


def file_path(value):
    if (not isinstance(value, str) or not value or len(value.encode()) > 240
            or '\\' in value or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or value.startswith(('/', '-')) or str(PurePosixPath(value)) != value
            or any(part in {'.', '..'} or part.lower() in {'.git', '.aps'} for part in value.split('/'))):
        raise PlannerError('WORKSPACE_PATH_INVALID', 'Нужен относительный путь без .git, .aps и переходов к родителям')
    return value


def text_file(value):
    if not isinstance(value, str) or '\0' in value or len(value.encode()) > MAX_FILE:
        raise PlannerError('WORKSPACE_FILE_LIMIT', 'Нужен UTF-8 текст не более 512 KiB; большие данные сохраняются как ArtifactRef')
    return value


class CodeRepository(GitBook):
    def revision(self, head, revision):
        sha = commit_id(revision)
        if not sha or not self.contains(sha, head):
            raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Версия отсутствует в истории рабочей области')
        _, parents = self.command('show', '-s', '--format=%P', sha)
        parent = parents.strip().split()[0] if parents.strip() else None
        files, before = self.files(sha), self.files(parent)
        return {'commit': sha, 'parent': parent, 'files': files, 'changes': [
            {'path': path, 'before': path in before, 'after': path in files}
            for path in sorted(files.keys() | before.keys()) if files.get(path) != before.get(path)]}

    def history(self, head, revision, limit):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise PlannerError('PAGE_INVALID', 'Страница истории содержит от 1 до 50 коммитов')
        anchor = commit_id(revision or head)
        if not self.contains(anchor, head):
            raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Версия отсутствует в истории рабочей области')
        _, raw = self.command('log', '--first-parent', '-z', '--format=%H%x00%P%x00%an%x00%at%x00%s',
                              '-n', str(limit), anchor)
        fields = raw.rstrip('\0').split('\0')
        rows = []
        for index in range(0, len(fields), 5):
            sha, parents, author, stamp, subject = fields[index:index + 5]
            rows.append({'commit': sha, 'parent': parents.split()[0] if parents else None,
                         'author': author, 'timestamp': int(stamp), 'message': subject})
        return {'commits': rows, 'next': rows[-1]['parent']}

    def files(self, commit):
        if commit is None:
            return {}
        _, text = self.command('ls-tree', '-r', '-z', '--long', commit_id(commit))
        files = {}
        for row in text.split('\0'):
            if not row:
                continue
            header, path = row.split('\t', 1)
            mode, kind, blob, size = header.split()
            if mode != '100644' or kind != 'blob' or int(size) > MAX_FILE:
                raise PlannerError('WORKSPACE_TREE_INVALID', 'Снимок содержит неподдерживаемый файл')
            files[file_path(path)] = {'git_blob': blob, 'bytes': int(size)}
        if len(files) > MAX_FILES or sum(row['bytes'] for row in files.values()) > MAX_TREE:
            raise PlannerError('WORKSPACE_TREE_LIMIT', 'Снимок превышает предел числа или размера файлов')
        return files

    def content(self, commit, path):
        path = file_path(path)
        if path not in self.files(commit):
            raise PlannerError('WORKSPACE_FILE_NOT_FOUND', 'Файл не найден')
        return text_file(self.read(path, commit))

    def prepare_files(self, changes, *, base, actor, request_id, message=None):
        if message is not None and (not isinstance(message, str) or not message.strip()
                                    or len(message) > 200 or not message.isprintable()):
            raise PlannerError('WORKSPACE_MESSAGE_INVALID', 'Введите однострочное сообщение до 200 символов')
        if not isinstance(changes, dict) or not 1 <= len(changes) <= 32:
            raise PlannerError('WORKSPACE_CHANGE_INVALID', 'Одна правка содержит от 1 до 32 файлов')
        for name, value in changes.items():
            file_path(name)
            if value is not None:
                text_file(value)
        self.initialize()
        if sum(path.stat().st_size for path in self.directory.rglob('*') if path.is_file()) > 64 * 1024**2:
            raise PlannerError('WORKSPACE_HISTORY_LIMIT', 'История рабочей области достигла 64 MiB')
        updated = dict(self.files(base))
        for name, value in changes.items():
            if value is None:
                updated.pop(name, None)
            else:
                updated[name] = {'bytes': len(value.encode())}
        if len(updated) > MAX_FILES or sum(row['bytes'] for row in updated.values()) > MAX_TREE:
            raise PlannerError('WORKSPACE_TREE_LIMIT', 'Снимок превышает 128 файлов или 8 MiB')
        if any(str(parent) in updated for name in updated for parent in PurePosixPath(name).parents):
            raise PlannerError('WORKSPACE_PATH_INVALID', 'Один путь не может быть одновременно файлом и каталогом')
        with tempfile.TemporaryDirectory(prefix='workspace-index-', dir=self.directory.parent) as directory:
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
            subject = message.strip() if message is not None else f'workspace: {request_id}'
            body = f'{subject}\n\nAPS-User: {actor}\nAPS-Request: {request_id}\n'
            _, commit = self.command('commit-tree', tree.strip(), *(['-p', base] if base else []), input=body.encode(), env=environment)
            commit = commit_id(commit.strip())
            # SQL is the visible head. These refs only retain immutable objects.
            self.command('update-ref', 'refs/aps/commits/' + commit, commit)
            return commit
