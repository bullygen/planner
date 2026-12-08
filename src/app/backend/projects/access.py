"""Capabilities and canonical JSON pointers; lists are indivisible ACL values."""

import re
from copy import deepcopy

from planner.errors import PlannerError

CAPABILITIES = frozenset({'read', 'edit', 'run', 'fork', 'fork.project', 'members', 'docs.edit'})
ROLES = {'reader': {'read'}, 'operator': {'read', 'run'},
         'editor': {'read', 'edit', 'fork'}, 'owner': CAPABILITIES}


def require_run_permissions(contracts):
    """A project run cannot grant administrator rights or request an external effect."""
    if any(item.side_effect_class == 'external' or 'admin' in item.permissions for item in contracts):
        raise PlannerError('PROJECT_FORBIDDEN', 'Эта заявка требует отдельного разрешения')


def pointer(value):
    if not isinstance(value, str) or (value and not value.startswith('/')) or re.search(r'~(?![01])', value):
        raise PlannerError('ACCESS_POLICY_INVALID', 'Нужен канонический JSON pointer')
    return tuple(part.replace('~1', '/').replace('~0', '~') for part in value.split('/')[1:]) if value else ()


def encode(parts):
    return ''.join('/' + part.replace('~', '~0').replace('/', '~1') for part in parts)


def contains(scopes, path):
    parts = pointer(path)
    return any(parts[:len(scope)] == scope for scope in map(pointer, scopes))


def policy(role, read_paths=('',), write_paths=('',), capabilities=None):
    if not isinstance(role, str) or role not in ROLES:
        raise PlannerError('ACCESS_POLICY_INVALID', 'Неизвестная роль проекта')
    if capabilities is not None and (not isinstance(capabilities, (list, tuple, set, frozenset))
                                     or any(not isinstance(item, str) for item in capabilities)):
        raise PlannerError('ACCESS_POLICY_INVALID', 'Нужен список имён прав')
    capabilities = set(ROLES[role] if capabilities is None else capabilities)
    if not capabilities <= CAPABILITIES or 'read' not in capabilities:
        raise PlannerError('ACCESS_POLICY_INVALID', 'Нужны известные права и read')
    for paths in (read_paths, write_paths):
        if not isinstance(paths, (tuple, list)) or len(paths) > 256:
            raise PlannerError('ACCESS_POLICY_INVALID', 'Нужен ограниченный список путей')
        for path in paths:
            pointer(path)
    if 'edit' in capabilities and any(not contains(read_paths, path) for path in write_paths):
        raise PlannerError('ACCESS_POLICY_INVALID', 'Редактирование требует чтения того же пути')
    return {'role': role, 'capabilities': sorted(capabilities), 'read_paths': list(read_paths),
            'write_paths': list(write_paths) if 'edit' in capabilities else []}


def require(access, capability, *, path=None):
    if capability not in access['capabilities'] or (path is not None and not contains(
            access['write_paths'] if capability == 'edit' else access['read_paths'], path)):
        raise PlannerError('PROJECT_FORBIDDEN', 'Недостаточно прав на это действие или часть проекта')


def project_view(document, scopes):
    """Never send hidden fields, values, list shape or even hidden key names."""
    missing = object()

    def visit(value, parts):
        if contains(scopes, encode(parts)):
            return deepcopy(value)
        if isinstance(value, dict):
            result = {}
            for key, child in value.items():
                visible = visit(child, (*parts, key))
                if visible is not missing:
                    result[key] = visible
            return result if result else missing
        return missing

    result = visit(document, ())
    return {} if result is missing else result


def changed_paths(before, after, parts=()):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() | after.keys():
            if key not in before or key not in after:
                yield encode((*parts, key))
            else:
                yield from changed_paths(before[key], after[key], (*parts, key))
    elif before != after:
        yield encode(parts)
