"""Bind generator data and environment to the existing RunScript contract."""

import re

from aps_app.scripts.spec import load_bundle, reference, validate_inputs
from planner.errors import PlannerError
from planner.storage.local_project_store import digest

FIELDS = ('argv', 'environment', 'inputs', 'seed')


def validate(value):
    if (not isinstance(value, dict) or set(value) != {*FIELDS, 'runtime_digest'}
            or not isinstance(value['runtime_digest'], str) or not re.fullmatch('[0-9a-f]{64}', value['runtime_digest'])):
        raise PlannerError('SOURCE_GENERATOR_EXECUTION_INVALID', 'execution задаёт argv/environment/inputs/seed и digest утверждённого runtime')
    validate_inputs(value)


def actual(spec, runtime_digest):
    return {**{key: spec[key] for key in FIELDS}, 'runtime_digest': runtime_digest}


def verify(store, project, spec, *, bundle=None):
    """Read only pinned metadata; never import or execute the user's generator."""
    from aps_app.code.project_source import manifest
    from aps_app.code.preparation_source import check_bundle_sources
    bundle = bundle or load_bundle(store, project, spec['code_ref'])
    if 'aps-project.json' not in bundle['files']:
        return None
    description = manifest(store.read_artifact(project, reference(bundle['files']['aps-project.json'])).decode('utf-8'))
    matches = [row for row in description.get('generators', {}).values() if row['entrypoint'] == spec['entrypoint']]
    if not matches:
        return None  # Other user scripts are not a preparation of this generator.
    generator, = matches
    if 'data_files' in generator or 'execution' in generator:
        check_bundle_sources(description, bundle)
    execution = generator.get('execution')
    if execution is not None and any(digest(execution[key]) != digest(spec[key]) for key in FIELDS):
        changed = [key for key in FIELDS if digest(execution[key]) != digest(spec[key])]
        raise PlannerError('SOURCE_GENERATOR_EXECUTION_MISMATCH', 'Параметры RunScript не совпадают с объявлением генератора', fields=changed)
    return execution
