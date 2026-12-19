"""Bind generator data and environment to the existing RunScript contract."""

from aps_app.projects.code.project_manifest import FIELDS, check_bundle_sources, validate_execution as validate
from aps_app.scripts.spec import load_bundle, reference
from planner.errors import PlannerError
from planner.domain.content import digest

__all__ = ["FIELDS", "actual", "validate", "verify"]


def actual(spec, runtime_digest):
    return {**{key: spec[key] for key in FIELDS}, 'runtime_digest': runtime_digest}


def verify(store, project, spec, *, bundle=None):
    """Read only pinned metadata; never import or execute the user's generator."""
    bundle = bundle or load_bundle(store, project, spec['code_ref'])
    from aps_app.projects.code.embedded import read_manifest
    description = read_manifest(bundle['files'], lambda path:
        store.read_artifact(project, reference(bundle['files'][path])).decode('utf-8'))
    if description is None:
        return None
    matches = [row for row in description.get('generators', {}).values() if row['entrypoint'] == spec['entrypoint']]
    if not matches:
        return None  # Other user scripts are not a preparation of this generator.
    generator, = matches
    if 'data_files' in generator or 'execution' in generator:
        check_bundle_sources(description, bundle)
    execution = generator.get('execution')
    if execution is None:
        return None
    changed = [key for key in FIELDS if digest(execution[key]) != digest(spec[key])]
    if changed:
        raise PlannerError('SOURCE_GENERATOR_EXECUTION_MISMATCH', 'Параметры RunScript не совпадают с объявлением генератора', fields=changed)
    return execution
