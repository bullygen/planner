"""Input errors, project-bound references and paged output. Never follow external URLs."""

import base64
import re
from urllib.parse import quote, unquote

from planner.domain.content import digest, json_bytes
from planner.errors import PlannerError


def invalid(field, expected='valid value', actual=None):
    raise PlannerError('INPUT_INVALID', 'Проверьте аргументы команды и схему операции',
                       field=field, expected=expected, actual=actual)


def ref(project, *parts):
    if not project:
        return '/'.join(['aps://account', *parts])
    return 'aps://projects/' + '/'.join(quote(str(part), safe='') for part in (project, *parts))


def resolve(value):
    if value == 'aps://account':
        return '', 'account', '', {}
    if value.startswith('aps://account/'):
        parts = value.split('/')
        if len(parts) == 5 and parts[3] in ('schema', 'details', 'example'):
            return '', parts[3], parts[4], {}
    if not value.startswith('aps://projects/') or len(value) > 4096:
        raise PlannerError('MCP_REFERENCE_INVALID', 'Используйте ссылку из APS')
    try:
        project, *path = [unquote(part, errors='strict') for part in value[15:].split('/')]
    except UnicodeError:
        raise PlannerError('MCP_REFERENCE_INVALID', 'Проверьте кодировку ссылки') from None
    if (not project or len(project) > 80 or ref(project, *path) != value
            or any(not v or v in ('.', '..') or '\0' in v for v in [project, *path])):
        raise PlannerError('MCP_REFERENCE_INVALID', 'Скопируйте полную ссылку из APS')
    match path:
        case []:
            return project, 'project', '', {}
        case ['branch' | 'workspace' | 'job' as kind, key]:
            return project, kind, key, {}
        case ['job', job, 'version', version] if re.fullmatch(r'[0-9]{1,18}', version):
            return project, 'job', job, {'expected_version': int(version)}
        case ['workspace', workspace, 'file', name]:
            return project, 'file', workspace, {'path': name}
        case ['document', source, revision, identifier]:
            return project, 'document', '', dict(source=source, revision=revision, identifier=identifier)
        case ['branch', branch, 'object', revision, name]:
            return project, 'object', branch, dict(revision=revision, object_name=name)
        case ['input', checksum]:
            return project, 'input', '', {'sha256': checksum}
        case ['operation', name]:
            return project, 'operation', '', {'section': 'operations', 'name': name}
        case ['schema' | 'details' | 'example' as kind, op]:
            return project, kind, op, {}
        case _:
            raise PlannerError('MCP_REFERENCE_INVALID', 'Скопируйте полную ссылку из APS')


def text_page(content, offset, limit):
    if offset > len(content) or limit > 32768:
        raise PlannerError('PAGE_INVALID', 'Проверьте позицию и размер страницы текста')
    text = content[offset:offset + limit]
    while len(json_bytes(text)) > 60000:
        text = text[:len(text) // 2]
    end = offset + len(text)
    return dict(content=text, offset=offset, next_offset=end, total_chars=len(content), truncated=end < len(content))


def file_page(path, offset, limit):
    size = path.stat().st_size
    if offset > size or limit > 98304:
        raise PlannerError('PAGE_INVALID', 'Проверьте границы двоичной страницы')
    with path.open('rb') as stream:
        stream.seek(offset)
        chunk = stream.read(min(limit, 45000))
    end = offset + len(chunk)
    return dict(base64=base64.b64encode(chunk).decode('ascii'), offset=offset, next_offset=end, size_bytes=size, truncated=end < size)


def page(value, rule, start, limit, fragment=0):
    """Split JSON separately from row cursors. Reassemble its string before parsing."""
    data = json_bytes(value)
    more = None
    if isinstance(value, dict):
        if value.get('truncated') is not False:
            for field in ('next_offset', 'next_after', 'next_revision', 'next'):
                if value.get(field) not in (None, ''):
                    more = value[field]
                    break
        if more is None and type(start) is int and type(value.get('total')) is int and start + limit < value['total']:
            more = start + limit
    size = limit if rule['paging'] == 'json' else 32768
    if (fragment or len(data) > 63000 or rule['paging'] == 'json' and len(data) > size or not isinstance(value, dict)):
        content = data.decode()
        chunk = text_page(content, fragment, min(size, 32768))
        value = {'sha256': digest(value), **chunk}
        if chunk['truncated']:
            return value, str(chunk['next_offset']) if rule['paging'] == 'json' else f"{start}:{chunk['next_offset']}"
    return value, str(more) if more is not None else None
