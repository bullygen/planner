"""Verified packaged text and installed planner source. Never execute tutorials."""

import base64
import hashlib
import json
from functools import lru_cache
from importlib import metadata
from pathlib import Path, PurePosixPath

import planner
from aps_app import PACKAGE_ROOT
from planner.errors import PlannerError


class ReferenceBook:
    def __init__(self, root=None):
        self.root = Path(root) if root else PACKAGE_ROOT / 'reference_data'
        self.manifest = None
        self.entries = {}
        self._cached_content = lru_cache(maxsize=256)(self._read_content)
        if (self.root / 'manifest.json').is_file():
            value = json.loads((self.root / 'manifest.json').read_text())
            body = {key: item for key, item in value.items() if key != 'digest'}
            observed = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            if observed != value.get('digest') or value.get('format_id') != 'aps-reference-book-1.0':
                raise PlannerError('REFERENCE_INTEGRITY', 'Не совпал manifest руководства')
            self.manifest = value
            self.entries = {row['id']: row for row in value['entries']}

    def _ready(self):
        if self.manifest is None:
            raise PlannerError('REFERENCE_UNAVAILABLE', 'В эту поставку не включены руководства; соберите reference bundle приложения')

    def content(self, identifier):
        return self._cached_content(identifier)

    def _read_content(self, identifier):
        self._ready()
        row = self.entries.get(identifier)
        if row is None:
            raise PlannerError('REFERENCE_NOT_FOUND', 'Страница не входит в поставку')
        if row['payload'] != row['sha256'] + '.txt' or len(row['sha256']) != 64 or any(c not in '0123456789abcdef' for c in row['sha256']):
            raise PlannerError('REFERENCE_INTEGRITY', 'Некорректное имя payload')
        raw = (self.root / row['payload']).read_bytes()
        if len(raw) != row['size_bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise PlannerError('REFERENCE_INTEGRITY', 'Содержимое руководства изменилось')
        return raw.decode('utf-8')

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('id', 'title', 'kind', 'book', 'sha256', 'size_bytes')}

    def index(self, *, query='', book=None, offset=0, limit=100):
        self._ready()
        if (book not in (None, 'planner', 'app', 'tutorials') or not isinstance(query, str) or len(query) > 256
                or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200):
            raise PlannerError('REFERENCE_QUERY_INVALID', 'Некорректные фильтр или размер страницы')
        terms = query.casefold().split()
        rows = [row for row in self.entries.values() if book is None or row['book'] == book]
        if terms:
            rows = [row for row in rows if all(term in (row['title'] + ' ' + row['id'] + ' ' + self.content(row['id'])).casefold() for term in terms)]
        return {'entries': [self._public(row) for row in rows[offset:offset + limit]], 'total': len(rows),
            'offset': offset, 'snapshot': self.manifest['digest'], 'source_commit': self.manifest['source_commit'],
            'source_dirty': self.manifest['source_dirty'], 'planner_version': metadata.version('asc-mission-planner'),
            'tutorial_execution': self.manifest['tutorial_execution']}

    def read(self, identifier, *, snapshot=None):
        self._ready()
        if snapshot is not None and snapshot != self.manifest['digest']:
            raise PlannerError('REFERENCE_VERSION_CHANGED', 'Поставка справки изменилась; обновите указатель')
        if identifier.startswith('src/planner/'):
            return self.installed_source(identifier)
        row = self.entries.get(identifier)
        if row is None:
            raise PlannerError('REFERENCE_NOT_FOUND', 'Страница не входит в поставку')
        content = self.content(identifier)
        entry_file = None
        folder = identifier.rpartition('/')[0]
        group = self.manifest.get('projects', {}).get(folder)
        project = {}
        if group:
            entry_file = 'main.py'
            project = {'project_root': folder, 'project_files': group['files'], 'project_digest': group['digest']}
        elif row['kind'] == 'tutorial' and ('PROJECT_CODE' in content or '@experiment(' in content):
            # Standalone lessons can use a function called run_experiment for unrelated examples.
            from aps_app.projects.code.embedded import declaration
            from aps_app.projects.code.project_source import symbol
            found = declaration(content)
            if found:
                entry_file = symbol(found[3]['entrypoint'])[0]
        return self._public(row) | project | {'content': content, 'project_entry_file': entry_file, 'description': row['description'],
            'imports': row['imports'], 'links': row['links'], 'snapshot': self.manifest['digest'],
            'source_commit': self.manifest['source_commit'], 'execution_status': 'NOT_EXECUTED',
            'planner_version': metadata.version('asc-mission-planner')}

    def project_files(self, record):
        """Read a complete tutorial from the same verified book as the selected page."""
        root = record.get('project_root')
        if not root:
            raise PlannerError('INPUT_INVALID', 'Выберите файл проекта сценария')
        sources = {}
        for name in record['project_files']:
            if not name or PurePosixPath(name).name != name or name in ('.', '..') or '\\' in name:
                raise PlannerError('REFERENCE_INTEGRITY', 'Некорректное имя файла проекта')
            sources[name] = self.content(root + '/' + name)
        return sources

    def installed_source(self, identifier):
        parts = PurePosixPath(identifier).parts
        if len(parts) < 3 or parts[:2] != ('src', 'planner') or '..' in parts or not identifier.endswith('.py'):
            raise PlannerError('REFERENCE_NOT_FOUND', 'Исходник не найден')
        relative = PurePosixPath(*parts[1:]).as_posix()
        distribution = metadata.distribution('asc-mission-planner')
        record = next((item for item in distribution.files or () if str(item) == relative), None)
        package = Path(distribution.locate_file('planner')).resolve()
        if Path(planner.__file__).resolve() != package / '__init__.py' or record is None or record.hash is None:
            raise PlannerError('REFERENCE_NOT_FOUND', 'Нужен исходник установленного wheel planner')
        path = Path(distribution.locate_file(record)).resolve()
        if not path.is_relative_to(package) or path.stat().st_size > 2 * 1024**2:
            raise PlannerError('REFERENCE_NOT_FOUND', 'Исходник недоступен')
        raw = path.read_bytes()
        checked = base64.urlsafe_b64encode(hashlib.new(record.hash.mode, raw).digest()).decode().rstrip('=')
        if checked != record.hash.value:
            raise PlannerError('REFERENCE_INTEGRITY', 'Исходник не совпал с RECORD библиотеки')
        return {'id': identifier, 'title': relative, 'kind': 'library_source', 'book': 'planner',
            'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw), 'content': raw.decode('utf-8'),
            'links': {}, 'imports': [], 'description': '', 'snapshot': self.manifest['digest'],
            'planner_version': distribution.version, 'source_commit': None, 'execution_status': 'NOT_EXECUTED'}
