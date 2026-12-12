"""Export contracts inside their installed environment; consume them as JSON.

No importer is invoked while validating a saved manifest. Entity schemas are
presentation metadata; MSB invariants and provider predicates remain runtime
checks. Unknown units/time/frame are explicit None, never inferred from names.
"""

import re
from copy import deepcopy

from planner.catalogue import catalogue_manifest

from planner.errors import PlannerError
from planner.domain.content import digest, json_bytes

FORMAT = 'aps-environment-1.0'
IMAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[a-f0-9]{64}')
FIELDS = {'format_id', 'catalogue', 'catalog_digest', 'engine_digest', 'software', 'executor',
          'image_ref', 'scientific_readiness', 'delivery', 'digest'}


def export_environment(*, planner=None, image_ref=None, allow_checkout=False, include_project_inputs=False):
    from importlib import metadata
    from pathlib import Path

    import aps_app
    import planner as core
    from aps_app.jobs.execution.environment import environment_digest, executor_manifest
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.runtime.provenance import software_manifest
    own = planner is None
    planner = planner or MissionPlanner(MissionProject(name='environment-catalogue'))
    try:
        installed = True
        for name, module, filename in (('asc-mission-planner', core, 'planner/__init__.py'),
                                       ('aps-app', aps_app, 'aps_app/__init__.py')):
            try:
                installed &= Path(module.__file__).resolve() == Path(metadata.distribution(name).locate_file(filename)).resolve()
            except metadata.PackageNotFoundError:
                installed = False
        if not installed and (not allow_checkout or image_ref is not None):
            raise PlannerError('ENVIRONMENT_NOT_INSTALLED', 'Экспортируйте manifest из установленных wheel; checkout разрешается явно только для разработки')
        catalogue = catalogue_manifest(planner)
        software, executor = software_manifest(planner=planner,include_project_inputs=include_project_inputs), executor_manifest()
        result = {'format_id': FORMAT, 'catalogue': catalogue, 'catalog_digest': digest(catalogue),
            'software': software, 'executor': executor, 'engine_digest': environment_digest(software, executor),
            'image_ref': image_ref, 'scientific_readiness': 'not_validated', 'delivery': 'installed' if installed else 'checkout'}
        result['digest'] = digest(result)
        return validate_environment(result)
    finally:
        if own:
            planner.close()


def validate_environment(value):
    """Check identities and structure, without loading modules named by the manifest."""
    try:
        return _validate_environment(value)
    except PlannerError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректная структура manifest') from error


def _validate_environment(value):
    if not isinstance(value, dict) or set(value) != FIELDS or value.get('format_id') != FORMAT:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужен manifest окружения известной версии')
    if value['image_ref'] is not None and (not isinstance(value['image_ref'], str) or not IMAGE.fullmatch(value['image_ref'])):
        raise PlannerError('ENVIRONMENT_IMAGE_INVALID', 'Нужен образ, закреплённый OCI digest')
    if value['image_ref'] is not None and value['delivery'] != 'installed':
        raise PlannerError('ENVIRONMENT_IMAGE_INVALID', 'Образ должен содержать установленные пакеты')
    if value['scientific_readiness'] != 'not_validated' or value['delivery'] not in {'installed', 'checkout'}:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Manifest не подтверждает научную приёмку')
    from aps_app.jobs.execution.environment import environment_digest
    if (digest({key: item for key, item in value.items() if key != 'digest'}) != value['digest']
            or digest(value['catalogue']) != value['catalog_digest']
            or environment_digest(value['software'], value['executor']) != value['engine_digest']):
        raise PlannerError('ENVIRONMENT_MANIFEST_CHANGED', 'Не совпали hashes manifest')
    catalogue = value['catalogue']
    if not isinstance(catalogue, dict) or set(catalogue) != {'operations', 'types', 'providers', 'engines', 'field_help'}:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректный каталог')
    if any(not isinstance(catalogue[key], dict) for key in ('operations', 'types', 'providers')):
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужны именованные записи каталога')
    routes = set()
    for identifier, entry in catalogue['operations'].items():
        if not isinstance(entry, dict) or not isinstance(entry.get('contract'), dict):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужна запись контракта операции')
        contract = entry['contract']
        if not {'operation', 'task', 'id', 'input_types', 'result_types'} <= set(contract) or not isinstance(contract['operation'], str):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Неполный контракт операции')
        if contract['task'] is not None and not isinstance(contract['task'], str):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректный task ID')
        route = (contract['operation'], contract['task'])
        if identifier != contract['id'] or digest(contract) != entry.get('contract_digest') or route in routes:
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Повреждён или повторён контракт операции')
        routes.add(route)
        if any(name not in catalogue['types'] for name in (*contract['input_types'], *contract['result_types'])):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Не описан публичный тип операции')
    json_bytes(value)
    return deepcopy(value)


def verify_environment(planner, fixed):
    """Called in the selected runtime before numerical execution."""
    expected = validate_environment(fixed)
    current = export_environment(planner=planner, image_ref=expected['image_ref'], allow_checkout=expected['delivery'] == 'checkout',
                                 include_project_inputs=expected['software'].get('input_scope')!='runtime')
    if current['digest'] != expected['digest']:
        raise PlannerError('ENVIRONMENT_MISMATCH', 'Код, зависимости или каталог выбранного окружения изменились')
    return current
