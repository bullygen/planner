"""Authenticated project articles; API never performs network Git operations."""

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from aps_app.docs_sync.service import Documentation
from planner.errors import PlannerError


def install_routes(app, projects, authorize, json_body):
    docs = Documentation(projects)
    app.state.documentation = docs

    @app.get('/api/v1/projects/{project_id}/docs')
    def index(project_id: str, request: Request, query: str = ''):
        principal = authorize(request, capability='read')
        result = docs.list(project_id, principal['user_id'], query=query)
        if 'scopes' in principal:
            result['can_edit'] = result['can_edit'] and 'docs.edit' in principal['scopes']
        return result

    @app.get('/api/v1/projects/{project_id}/doc-history')
    def history(project_id: str, path: str, request: Request, revision: str | None = None, offset: int = 0, limit: int = 20):
        actor = authorize(request, capability='read')['user_id']
        return docs.history(project_id, actor, path, revision=revision, offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/doc-drafts/{draft_id}')
    def draft(project_id: str, draft_id: str, request: Request):
        return docs.draft(project_id, authorize(request, capability='read')['user_id'], draft_id)

    @app.get('/api/v1/projects/{project_id}/docs/{path:path}')
    def read(project_id: str, path: str, request: Request, revision: str | None = None):
        return docs.read(project_id, authorize(request, capability='read')['user_id'], path, revision=revision)

    @app.post('/api/v1/projects/{project_id}/docs/{path:path}')
    async def save(project_id: str, path: str, request: Request):
        actor = authorize(request, mutation=True, capability='docs.edit')['user_id']
        body = await json_body(request)
        if not {'base_commit', 'markdown'} <= set(body) or set(body) - {'base_commit', 'markdown', 'subject'}:
            raise PlannerError('DOC_INPUT_INVALID', 'Нужны исходный commit и Markdown')
        result = await run_in_threadpool(docs.save, project_id, actor, path=path,
            request_key=request.headers.get('idempotency-key'), **body)
        status = 409 if result['status'] == 'CONFLICT' else 503 if result['status'] in {'DRAFT', 'PREPARED'} else 200
        return JSONResponse(result, status_code=status)
