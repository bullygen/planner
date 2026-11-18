"""Versioned, non-executing migration of saved projects across the package rename.

Native MSB wire IDs are short class names and remain unchanged. Qualified names
in client metadata resolve through an explicit allowlist; opaque physical JSON,
published entities, journals and old JobEnvelope identities are never rewritten.
"""

import argparse
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_type_hints

from msb_arch import BaseContainer, BaseEntity, Project

from planner.domain import DOMAIN_TYPES, ArtifactRef
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, digest, file_digest, json_bytes

VERSION = '1.0'


def _type_aliases():
    aliases = {}
    for kind in DOMAIN_TYPES:
        current = kind.__module__ + '.' + kind.__qualname__
        names = {kind.__name__, current, 'planner.domain.' + kind.__name__}
        names |= {'mission_planner' + name[len('planner'):] for name in tuple(names)
                  if name.startswith('planner.')}
        for name in names:
            if name in aliases and aliases[name] is not kind:
                raise PlannerError('TYPE_ALIAS_CONFLICT', 'Неоднозначный публичный идентификатор типа')
            aliases[name] = kind
    return aliases


_ALIASES = _type_aliases()
TYPE_ALIASES = {name: kind.__module__ + '.' + kind.__qualname__ for name, kind in sorted(_ALIASES.items())}


def resolve_type_alias(name, *, version=VERSION):
    """Resolve only registered core types; never call importlib with user content."""
    if version != VERSION:
        raise PlannerError('MIGRATION_VERSION_UNSUPPORTED', 'Неизвестная версия карты типов')
    if not isinstance(name, str) or name not in _ALIASES:
        raise PlannerError('TYPE_ALIAS_UNKNOWN', 'Тип отсутствует в разрешённой карте миграции')
    return _ALIASES[name]


def _references(project):
    """Inspect actual typed references, without interpreting 'type' inside raw payloads."""
    seen, references = set(), {}

    def visit(value):
        if id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, ArtifactRef):
            references[value.relative_path, value.sha256, value.size_bytes] = value
        elif isinstance(value, (BaseEntity, BaseContainer, Project)):
            if isinstance(value, (BaseContainer, Project)):
                for child in value.get_items():
                    visit(child)
            for name in get_type_hints(type(value)):
                if not name.startswith('_'):
                    visit(getattr(value, name, None))
        elif isinstance(value, dict):
            for child in value.values():
                visit(child)
        elif isinstance(value, (tuple, list)):
            for child in value:
                visit(child)

    visit(project)
    return list(references.values())


def migrate_project(store, source_id, target_id, *, dry_run=True, version=VERSION):
    """Validate, copy through ProjectStore bundles, then publish the checked copy.

This migrates a saved project, not active server queue leases. Completed run
files and input snapshots retain their original identities and provenance.
"""
    if version != VERSION:
        raise PlannerError('MIGRATION_VERSION_UNSUPPORTED', 'Неизвестная версия миграции')
    if source_id == target_id:
        raise PlannerError('MIGRATION_TARGET_REQUIRED', 'Для миграции нужен отдельный проект')
    destination = store.project_path(target_id)
    if destination.exists():
        raise PlannerError('PROJECT_EXISTS', 'Миграция не перезаписывает существующий проект')
    with store.lock(source_id) as source:
        project = store.open(source_id)
        original = project.to_dict()
        snapshot = (source / 'project.json').read_bytes()
        checked = store.verify(source_id)
        if not checked['ok']:
            raise PlannerError('ARTIFACT_CORRUPTED', 'Исходный CAS не прошёл проверку', corrupted=checked['corrupted'])
        references = _references(project)
        for reference in references:
            try:
                store.artifact_path(source_id, reference)
            except FileNotFoundError as error:
                raise PlannerError('ARTIFACT_CORRUPTED', 'В исходном проекте отсутствуют необходимые байты') from error
        report = {'schema': 'planner-package-migration-1.0', 'migration_version': version,
                  'source_id': source_id, 'target_id': target_id, 'dry_run': bool(dry_run),
                  'source_fingerprint': project.fingerprint(), 'source_json_sha256': digest(snapshot),
                  'wire_format_changed': False, 'wire_types': 'unchanged MSB short names',
                  'type_aliases_sha256': digest(TYPE_ALIASES), 'artifacts_checked': checked['artifacts_checked'],
                  'typed_references_checked': len(references), 'models_executed': False,
                  'queue_leases_migrated': False, 'user_code_rewritten': False}
        if dry_run:
            return report
        # Only public store operations touch project contents. The intermediate
        # project is private; no partially written target appears in the store.
        with TemporaryDirectory(prefix='package-migration-', dir=store.root) as temporary:
            temporary = Path(temporary)
            bundle = store.export_bundle(source_id, temporary / 'original.tar.gz')
            staging = ProjectStore(temporary / 'stage', quota_bytes=store.quota_bytes)
            migrated = staging.import_bundle(target_id, bundle)
            expected = deepcopy(original)
            expected['name'] = target_id
            if migrated.to_dict() != expected:
                raise PlannerError('MIGRATION_CONTENT_CHANGED', 'При переносе изменилось содержимое проекта')
            reference = staging.put_artifact(target_id, snapshot, role='migration-source', media_type='application/json')
            report.update(target_fingerprint=migrated.fingerprint(), source_snapshot=reference.to_dict())
            staging.upload(target_id, 'migrations/package-1.0.json', json_bytes(report))
            if not staging.verify(target_id)['ok']:
                raise PlannerError('ARTIFACT_CORRUPTED', 'Копия CAS не прошла проверку')
            final_bundle = staging.export_bundle(target_id, temporary / 'migrated.tar.gz')
            if file_digest(source / 'project.json') != report['source_json_sha256']:
                raise PlannerError('REVISION_CONFLICT', 'Исходный проект изменился во время миграции')
            published = store.import_bundle(target_id, final_bundle)
            assert published.fingerprint() == report['target_fingerprint']
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', required=True, type=Path)
    parser.add_argument('--source', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--apply', action='store_true', help='Создать проверенную копию; иначе только dry-run')
    args = parser.parse_args()
    print(json.dumps(migrate_project(ProjectStore(args.data_root), args.source, args.target,
                                    dry_run=not args.apply), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
