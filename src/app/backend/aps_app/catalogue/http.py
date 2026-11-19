"""Default installed catalogue and approved environments; no user code execution."""

from functools import lru_cache

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from aps_app.catalogue.connections import compatibility
from aps_app.catalogue.manifest import catalogue_manifest
from aps_app.catalogue.store import EnvironmentStore
from aps_app.projects.access import require
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.runtime.compute_budget import default_limits
from planner.storage.local_project_store import digest


def install_routes(app, projects, authorize, json_body):
    @lru_cache(maxsize=1)
    def local_catalogue():
        with MissionPlanner(MissionProject(name='interface-catalogue'), plugins=projects.plugins) as planner:
            catalogue = catalogue_manifest(planner)
            public = planner.get_catalogue()
            return {'catalogue': catalogue, 'catalog_digest': digest(catalogue),
                'input_forms': public['input_forms'], 'configuration_types': public['configuration_types'],
                'budget_max': default_limits(), 'scientific_readiness': 'not_validated'}

    def access(project, actor):
        with projects.database.transaction() as connection:
            _, policy = projects._access(connection, project, actor)
            require(policy, 'read')

    @app.get('/api/v1/projects/{project_id}/runtime-catalogue')
    def catalogue(project_id: str, request: Request):
        access(project_id, authorize(request, capability='read')['user_id'])
        return local_catalogue()

    @app.post('/api/v1/projects/{project_id}/connections/check')
    async def check(project_id: str, request: Request):
        access(project_id, authorize(request, capability='read')['user_id'])
        body = await json_body(request)
        if not {'source_operation', 'target_operation'} <= set(body) or set(body) - {
                'source_operation', 'target_operation', 'environment'}:
            raise PlannerError('CONNECTION_INPUT_INVALID', 'Нужны ID двух операций и необязательное окружение')
        if any(not isinstance(body[key], str) for key in ('source_operation', 'target_operation')):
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
        source = catalogue['operations'].get(body['source_operation'])
        target = catalogue['operations'].get(body['target_operation'])
        if source is None or target is None:
            return {'status': 'UNKNOWN', 'diagnostics': [{'field': 'operation', 'message': 'Операция отсутствует в выбранном каталоге'}],
                    'catalog_digest': selected['catalog_digest'], 'scientific_validation': False}
        return compatibility(source['output_port'], target['input_port'], catalogue['types']) | {
            'catalog_digest': selected['catalog_digest']}
