"""Project run context from existing submissions and immutable manifests."""

from fastapi import Request
from sqlalchemy import select

from aps_app.db.schema import jobs, submissions, workspace_runs
from aps_app.projects.access import require


def list_runs(projects, project_id, branch_id, actor, *, offset, limit, revision, all_branches, by_completion=False):
    projects._page(limit, offset)
    with projects.database.transaction() as connection:
        _, policy = projects._access(connection, project_id, actor)
        require(policy, 'read', path='')
        projects._branch(connection, project_id, branch_id)
        query = select(jobs.c.id, jobs.c.operation, jobs.c.object_name, jobs.c.status, jobs.c.created_at,
            jobs.c.result_name, (submissions.c.user_id == actor).label('own_run'), submissions.c.branch_id, submissions.c.revision, workspace_runs.c.code_commit).join_from(jobs, submissions,
            jobs.c.id == submissions.c.job_id).outerjoin(workspace_runs, jobs.c.id == workspace_runs.c.job_id
            ).where(submissions.c.project_id == project_id, jobs.c.status != 'DELETED')
        if not all_branches:
            query = query.where(submissions.c.branch_id == branch_id)
        if revision is not None:
            projects._revision(connection, project_id, revision)
            query = query.where(submissions.c.revision == revision)
        if by_completion:
            # COMPLETE is terminal. A long run can publish after a newer submission.
            query = query.add_columns(jobs.c.updated_at).order_by(jobs.c.updated_at.desc())
        rows = connection.execute(query.order_by(jobs.c.created_at.desc(), jobs.c.id).offset(offset).limit(limit)).mappings()
        return {'runs': [dict(row) | {'can_delete': bool(row['own_run'] and 'run' in policy['capabilities']
            and row['status'] == 'COMPLETE')} for row in rows], 'offset': offset}


def training_results(projects, project_id, branch_id, actor, *, revision, graph, step, offset, limit):
    from planner.domain import ArtifactRef, TrainingRun
    from planner.domain.jobs.run_outputs import recorded_output

    projects._page(limit, offset)
    with projects.database.transaction() as connection:
        _, access = projects._access(connection, project_id, actor)
        require(access, 'read', path='')
        projects._branch(connection, project_id, branch_id)
        projects._revision(connection, project_id, revision)
        query = select(jobs.c.id, jobs.c.result_name, jobs.c.created_at).join_from(
            jobs, submissions, jobs.c.id == submissions.c.job_id).where(
            submissions.c.project_id == project_id, submissions.c.branch_id == branch_id,
            submissions.c.revision == revision, jobs.c.operation == 'run_training_pipeline',
            jobs.c.object_name == graph, jobs.c.status == 'COMPLETE')
        rows = connection.execute(query.order_by(jobs.c.created_at.desc(), jobs.c.id)
                                  .offset(offset).limit(limit + 1)).mappings().all()
        results = []
        if rows:
            project, publications = projects.published_view(project_id)
            for row in rows[:limit]:
                result = project.get_item(row['result_name'])
                if not result or getattr(result, 'data', {}).get('status') != 'COMPLETE':
                    continue
                entry = result.data.get('steps', {}).get(step, {})
                if entry.get('status') != 'COMPLETE' or entry.get('output', {}).get('type') != 'TrainingRun':
                    continue
                _, trained = recorded_output(project, publications, result, operation='run_training_pipeline', step=step)
                if isinstance(trained, TrainingRun):
                    weights = [{'sha256': ref.sha256, 'size_bytes': ref.size_bytes} for ref in trained.artifacts
                               if ref.role in ('model-weights', 'external-state:weights')]
                    if weights:
                        initial_contract = trained.provenance.get('initial_model_contract')
                        if isinstance(initial_contract, ArtifactRef):
                            initial_contract = initial_contract.to_dict()
                        results.append({'job': row['id'], 'revision': revision, 'step': step, 'name': trained.name,
                                        'created_at': row['created_at'], 'weights': weights,
                                        'dataset_id': trained.dataset_manifest.get('dataset_id'),
                                        'module': trained.config.get('external_module'),
                                        'datasets': [ref.sha256 for ref in trained.artifacts if ref.role == 'external-training-data'],
                                        'initial_contract': initial_contract.get('sha256') if isinstance(initial_contract, dict) else None})
        return {'results': results, 'next_offset': offset + limit if len(rows) > limit else None}


def run_context(projects, project_id, job_id, actor):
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


def install_routes(app, projects, authorize):
    @app.delete('/api/v1/projects/{project_id}/jobs/{job_id}/result')
    def remove(project_id: str, job_id: str, revision: str, request: Request):
        from aps_app.projects.results.removal import delete_result
        actor = authorize(request, capability='run', mutation=True)['user_id']
        return delete_result(projects, project_id, job_id, actor, revision)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/runs')
    def runs(project_id: str, branch_id: str, request: Request, offset: int = 0, limit: int = 20,
             revision: str | None = None, all_branches: bool = False, by_completion: bool = False):
        actor = authorize(request, capability='read')['user_id']
        return list_runs(projects, project_id, branch_id, actor, offset=offset, limit=limit,
                         revision=revision, all_branches=all_branches, by_completion=by_completion)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/training-results')
    def training(project_id: str, branch_id: str, request: Request, revision: str,
                 graph: str, step: str, offset: int = 0, limit: int = 10):
        actor = authorize(request, capability='read')['user_id']
        return training_results(projects, project_id, branch_id, actor, revision=revision, graph=graph,
                                step=step, offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/context')
    def context(project_id: str, job_id: str, request: Request):
        return run_context(projects, project_id, job_id, authorize(request, capability='read')['user_id'])
