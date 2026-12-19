"""Default installed catalogue and approved environments; no user code execution."""

from functools import lru_cache

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select

from aps_app.projects.catalogue.connections import compatibility
from aps_app.projects.catalogue.forms import form_schemas
from planner.catalogue import catalogue_snapshot
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.db.schema import resource_pools
from aps_app.jobs import executor_matches
from aps_app.jobs.queue.resource_policy import policy_status
from aps_app.jobs.queue.resources import ResourceStore
from aps_app.projects.access import encode, require
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.domain.content import digest, json_bytes


def install_routes(app, projects, authorize, json_body):
    @lru_cache(maxsize=1)
    def local_catalogue():
        with MissionPlanner(MissionProject(name='interface-catalogue'), plugins=projects.plugins) as planner:
            catalogue, public = catalogue_snapshot(planner)
            return {'catalogue': catalogue, 'catalog_digest': digest(catalogue),
                'input_forms': public['input_forms'], 'configuration_types': public['configuration_types'],
                'system_inputs': public['system_inputs'],
                'form_schemas': form_schemas(public, catalogue),
                'scientific_readiness': 'not_validated'}

    @lru_cache(maxsize=1)
    def local_environment():
        from aps_app.projects.catalogue.manifest import export_environment
        with MissionPlanner(MissionProject(name='run-options'), plugins=projects.plugins, artifact_store=projects.store) as planner:
            return export_environment(planner=planner, allow_checkout=True)

    app.state.runtime_catalogue = local_catalogue

    def budgets():
        policy = policy_status(projects.store.root)
        limits = {kind: values | {key: min(values[key], ceiling) for key, ceiling in policy['ceilings'][kind].items()}
                  for kind, values in policy['policies'].items()}
        return {'limits': limits, 'revision': policy['revision'], 'enforcement': policy['enforcement']}

    def access(project, actor):
        with projects.database.transaction() as connection:
            _, policy = projects._access(connection, project, actor)
            require(policy, 'read')

    @app.get('/api/v1/projects/{project_id}/runtime-catalogue')
    def catalogue(project_id: str, request: Request):
        access(project_id, authorize(request, capability='read')['user_id'])
        return local_catalogue() | {'budget_max': budgets()['limits']['worker']}

    def readable_item(project_id, branch_id, actor, revision, object_name):
        with projects.database.transaction() as connection:
            _, policy = projects._access(connection, project_id, actor)
            require(policy, 'read', path=encode(('items', object_name)))
        visible = projects.read(project_id, branch_id, actor, revision=revision)['project']
        entity = visible.get('items', {}).get(object_name)
        if entity is None:
            raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Объект не найден или недоступен')
        return entity

    def describe_input(project_id, object_name, entity):
        from planner.storage.payloads import hydrate

        remaining = 4 * 1024**2 - len(json_bytes(entity))
        def check_size(size):
            nonlocal remaining
            remaining -= size
            if remaining < 0:
                raise PlannerError('INPUT_DESCRIPTION_REQUIRES_JOB', 'Для этого входа подготовьте описание отдельным заданием')

        class PayloadReader:
            def read_artifact(self, project, reference):
                check_size(reference.size_bytes)
                return projects.store.read_artifact(project, reference)

        check_size(0)
        isolated = MissionProject.from_dict({'type':'MissionProject','name':project_id,'items':{object_name:entity}})
        return isolated, hydrate(isolated.get_item(object_name), PayloadReader(), project_id)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/passport-fields')
    def passport_fields(project_id: str, branch_id: str, request: Request, revision: str, object_name: str):
        actor = authorize(request, capability='read')['user_id']
        return passport_fields_for(project_id, branch_id, actor, revision, object_name)

    def passport_fields_for(project_id, branch_id, actor, revision, object_name):
        from planner.authoring import PARAMETER_REGISTRY_FORMAT, spacecraft_parameter_fields

        entity = readable_item(project_id, branch_id, actor, revision, object_name)
        if entity.get('format_id') != PARAMETER_REGISTRY_FORMAT:
            raise PlannerError('DATA_FORMAT_MISMATCH', 'Выберите паспорт параметров')
        _, materialized = describe_input(project_id, object_name, entity)
        return spacecraft_parameter_fields(materialized)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/input-description')
    def input_description(project_id: str, branch_id: str, request: Request, revision: str, object_name: str,
                          adapter: str | None = None):
        actor = authorize(request, capability='read')['user_id']
        return input_description_for(project_id, branch_id, actor, revision, object_name, adapter)

    def input_description_for(project_id, branch_id, actor, revision, object_name, adapter):
        entity = readable_item(project_id, branch_id, actor, revision, object_name)
        isolated, materialized = describe_input(project_id, object_name, entity)
        with MissionPlanner(isolated, plugins=projects.plugins) as planner:
            result = planner.run_task(materialized, task='inspect_system_input', adapter=adapter)
        objects = [{key: row[key] for key in ('id', 'title', 'roles', 'stateful', 'state_owner_id', 'state_sources') if key in row}
                   for row in result['objects'][:200]]
        return {'revision': revision, 'object_name': object_name, 'adapter': result['adapter'], 'clock': result['clock'],
            'objects': objects, 'truncated': len(result['objects']) > 200, 'scope': result['scope'], 'scientific_validation': False}

    @app.get('/api/v1/projects/{project_id}/run-options')
    def run_options(project_id: str, request: Request):
        return options(project_id, authorize(request, capability='read')['user_id'])

    def options(project_id, actor):
        access(project_id, actor)
        current = local_environment()
        registry = EnvironmentStore(projects.database)
        with projects.database.transaction() as connection:
            pools = [ResourceStore._pool(row) for row in connection.execute(select(resource_pools)).mappings()]

        def trainer_pool(engine_digest, container):
            if not pools:
                return 'unconfigured'
            for pool in pools:
                if pool['enabled'] and 'trainer' in pool['kinds'] and executor_matches('podman' if container else None, pool['executor']):
                    if pool['environments'] is None or engine_digest in pool['environments']:
                        return 'configured'
            return 'no_match'

        environments = []
        for row in registry.list():
            manifest = registry.manifest(row['manifest_digest'])
            # Same comparison as verify_environment, without importing a foreign
            # provider or claiming its image was actually launched.
            expected = {**current, 'image_ref': manifest['image_ref']}
            expected['digest'] = digest({key: value for key, value in expected.items() if key != 'digest'})
            compatible = expected['digest'] == manifest['digest'] and not (
                manifest['image_ref'] is not None and current['delivery'] != 'installed')
            environments.append(row | {'available': row['enabled'] and compatible,
                'container_image': manifest['image_ref'] is not None,
                'trainer_pool': trainer_pool(manifest['engine_digest'], manifest['image_ref'] is not None),
                'reason': 'disabled' if not row['enabled'] else 'different_runtime' if not compatible else None,
                'catalog_digest': manifest['catalog_digest'], 'engine_digest': manifest['engine_digest'],
                'scientific_readiness': manifest['scientific_readiness']})
        return {'budget': budgets(), 'environments': environments,
            'current': {key: current[key] for key in ('engine_digest', 'catalog_digest', 'delivery', 'scientific_readiness')}
                | {'trainer_pool': trainer_pool(current['engine_digest'], False),
                   'script_sandbox': executor_matches('sandbox', 'offline-process')},
            'execution': 'process_runtime', 'capacity_reserved': False}

    @app.post('/api/v1/projects/{project_id}/connections/check')
    async def check(project_id: str, request: Request):
        actor = authorize(request, capability='read')['user_id']
        return await check_connection(project_id, actor, await json_body(request))

    async def check_connection(project_id, actor, body):
        access(project_id, actor)
        if 'target_operation' not in body or ('source_operation' in body) == ('source_entity' in body) or set(body) - {
                'source_operation', 'source_entity', 'target_operation', 'environment'}:
            raise PlannerError('CONNECTION_INPUT_INVALID', 'Нужны источник и ID операции назначения')
        if not isinstance(body['target_operation'], str) or ('source_operation' in body and not isinstance(body['source_operation'], str)):
            raise PlannerError('CONNECTION_INPUT_INVALID', 'ID операций должны быть строками')
        environment = body.get('environment')
        if environment is None:
            selected = await run_in_threadpool(local_catalogue)
        else:
            if not isinstance(environment, dict) or set(environment) != {'id', 'revision'}:
                raise PlannerError('CONNECTION_INPUT_INVALID', 'Нужны id/revision окружения')
            _, manifest = EnvironmentStore(projects.database).select(environment['id'], environment['revision'])
            selected = manifest
        catalogue = selected['catalogue']
        source = catalogue['operations'].get(body.get('source_operation'))
        if 'source_entity' in body:
            reference = body['source_entity']
            if (not isinstance(reference, dict) or set(reference) != {'branch_id', 'revision', 'object_name'}
                    or any(not isinstance(value, str) or not value for value in reference.values())):
                raise PlannerError('CONNECTION_INPUT_INVALID', 'Нужны branch_id/revision/object_name источника')
            snapshot = await run_in_threadpool(projects.read, project_id, reference['branch_id'], actor,
                                               revision=reference['revision'])
            entity = snapshot['project'].get('items', {}).get(reference['object_name'], {})
            # Only the authorized projection is available, never the hidden object.
            source = {'output_port': {'types': [entity['type']] if entity.get('type') in catalogue['types'] else [],
                'formats': [entity['format_id']] if isinstance(entity.get('format_id'), str) else [],
                'cardinality': 'one'}}
        target = catalogue['operations'].get(body['target_operation'])
        if source is None or target is None:
            return {'status': 'UNKNOWN', 'diagnostics': [{'field': 'operation', 'message': 'Операция отсутствует в выбранном каталоге'}],
                    'catalog_digest': selected['catalog_digest'], 'scientific_validation': False}
        return compatibility(source['output_port'], target['input_port'], catalogue['types']) | {
            'catalog_digest': selected['catalog_digest']}

    # Both transports use the same validated, account-scoped catalogue operations.
    app.state.run_options = options
    app.state.check_connection = check_connection
    app.state.parameter_fields = passport_fields_for
    app.state.input_description = input_description_for
