"""Freeze ordinary user files as existing CAS references and a DataProduct."""

import ast

from aps_app.projects.code.preparation.generator_inputs import verify
from aps_app.scripts.spec import BUNDLE, FORMAT, load_bundle, reference, validate_spec
from aps_app.workspaces.source.git import MAX_FILE, MAX_FILES, MAX_TREE, file_path
from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.domain.content import json_bytes


def freeze_code(store, project, files):
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Нужно от 1 до 128 файлов')
    content = {}
    for path, value in files.items():
        file_path(path)
        if not isinstance(value, str) or '\0' in value or len(value.encode()) > MAX_FILE:
            raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Файлы кода — UTF-8 тексты до 512 KiB')
        content[path] = value.encode()
    if sum(map(len, content.values())) > MAX_TREE:
        raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Дерево кода превышает 8 MiB')
    refs = {path: store.put_artifact(project, data, role='script-code', media_type='text/plain')
            for path, data in sorted(content.items())}
    manifest = {'format_id': BUNDLE, 'files': {path: ref.to_dict() for path, ref in refs.items()}}
    code = store.put_artifact(project, json_bytes(manifest), role='script-code-manifest')
    return code, refs


def declaration(store, project, *, name, files, entrypoint, inputs, outputs, seed, disk_bytes, log_bytes,
                argv=(), environment=None, provenance=None):
    """Caller owns the full program and output schema; no experiment is selected here."""
    if not isinstance(name, str) or not name or not isinstance(inputs, dict):
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Нужны имя программы и именованные входы')
    code, refs = freeze_code(store, project, files)
    return DataProduct(name=name, format_id=FORMAT, artifacts={'code/' + path: ref for path, ref in refs.items()},
        data={'code_ref': code.to_dict(), 'entrypoint': entrypoint, 'argv': list(argv), 'environment': environment or {},
            'inputs': {name: ref.to_dict() if hasattr(ref, 'to_dict') else ref for name, ref in inputs.items()},
            'outputs': outputs, 'seed': seed, 'network': 'none', 'disk_bytes': disk_bytes, 'log_bytes': log_bytes},
        provenance=provenance or {})


def validate_declared_code(subject, attributes, context):
    script = validate_spec(subject, context)
    value = script.data
    if context is None or context.artifact_store is None:
        raise PlannerError('SCRIPT_INPUT_REQUIRED', 'Проверка требует разрешённый ProjectStore')
    store, project = context.artifact_store, context.project.name
    bundle = load_bundle(store, project, value['code_ref'])
    if value['entrypoint'] not in bundle['files']:
        raise PlannerError('SCRIPT_ENTRYPOINT_INVALID', 'Entry point отсутствует в code bundle')
    for ref in [*bundle['files'].values(), *value['inputs'].values()]:
        store.artifact_path(project, reference(ref))
    try:
        text = store.read_artifact(project, reference(bundle['files'][value['entrypoint']])).decode('utf-8')
        ast.parse(text)
    except (UnicodeError, SyntaxError, RecursionError, ValueError) as error:
        raise PlannerError('SCRIPT_SYNTAX', 'Entry point содержит некорректный Python/UTF-8') from error
    verify(store, project, value, bundle=bundle)
    expected = {'code/' + path: ref for path, ref in bundle['files'].items()}
    actual = {path: reference(ref.to_dict()).to_dict() for path, ref in script.artifacts.items()}
    if actual != expected:
        raise PlannerError('SCRIPT_BUNDLE_INVALID', 'Каждый файл code bundle должен быть явным входным ArtifactRef')


def stage_code(input_root, store, project, spec):
    """Controller-created named files live in the read-only input mount."""
    from pathlib import Path

    from aps_app.jobs.offline.bundle import verify_reference
    from planner.storage.local_project_store import file_digest
    manifest = load_bundle(store, project, spec['code_ref'])
    root = Path(input_root) / 'code'
    root.mkdir(mode=0o700)
    for name, value in manifest['files'].items():
        ref = reference(value)
        source = verify_reference(Path(input_root) / 'artifacts', ref)
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        if file_digest(target) != ref.sha256:
            raise PlannerError('SCRIPT_CODE_CHANGED', 'Копия кода не соответствует закреплённым байтам')
        target.chmod(0o444)
    root.chmod(0o555)
