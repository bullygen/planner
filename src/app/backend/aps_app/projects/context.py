"""Project run context from existing submissions and immutable manifests."""

from fastapi import Request
from sqlalchemy import select

from aps_app.db.schema import jobs, submissions, workspace_runs
from aps_app.projects.access import require


def install_routes(app, projects, authorize):
    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/runs')
    def runs(project_id: str, branch_id: str, request: Request, offset: int = 0, limit: int = 20, revision: str | None = None):
        actor = authorize(request, capability='read')['user_id']
        projects._page(limit, offset)
        with projects.database.transaction() as connection:
            _, policy = projects._access(connection, project_id, actor)
            require(policy, 'read', path='')
            projects._branch(connection, project_id, branch_id)
            query = select(jobs.c.id, jobs.c.operation, jobs.c.object_name, jobs.c.status, jobs.c.created_at,
                jobs.c.result_name, submissions.c.revision, workspace_runs.c.code_commit).join_from(jobs, submissions,
                jobs.c.id == submissions.c.job_id).outerjoin(workspace_runs, jobs.c.id == workspace_runs.c.job_id
                ).where(submissions.c.project_id == project_id, submissions.c.branch_id == branch_id)
            if revision is not None:
                projects._revision(connection, project_id, revision)
                query = query.where(submissions.c.revision == revision)
            rows = connection.execute(query.order_by(jobs.c.created_at.desc(), jobs.c.id).offset(offset).limit(limit)).mappings()
            return {'runs': [dict(row) for row in rows], 'offset': offset}

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/context')
    def run_context(project_id: str, job_id: str, request: Request):
        actor = authorize(request, capability='read')['user_id']
        state = projects.read_job(project_id, job_id, actor)
        if state['status'] != 'COMPLETE':
            return {'job': state, 'manifest': None, 'engine_usage': 'NOT_PUBLISHED'}
        published = projects.read_job(project_id, job_id, actor, result=True)
        manifest = published['manifest']
        inputs = projects.read(project_id, state['branch_id'], actor, revision=state['revision'])
        # versions.engines is the complete registry, not a list of called engines.
        return {'job': state, 'manifest': manifest, 'engine_usage': 'PER_ENGINE_CALLS_NOT_RECORDED',
            'registry': [row['spec'] for row in manifest['versions'].get('engines', []) if 'spec' in row],
            'outputs': manifest['provenance'].get('outputs', []), 'result': published['result'],
            'input_project': inputs['project'],
            'measurement_reference': manifest['provenance'].get('evaluation_measurements')}
