"""Installed script publication/submission receipts retain the original code and revision."""

import pytest
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore

from planner import MissionPlanner
from planner.errors import PlannerError
from planner.storage.local_project_store import digest

from .test_workspace_scripts import rig

__all__ = ['rig']


def test_script_receipt_survives_private_edits_and_lost_submit_response(rig, monkeypatch):
    projects, workspaces, project, workspace, config = rig
    projects.jobs = JobManager(projects.store, plugins=projects.plugins, queue_store=SQLQueueStore(projects.database))
    snapshot = projects.store.open(project)
    with MissionPlanner(snapshot, plugins=projects.plugins) as planner:
        manifest = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'b' * 64)
    EnvironmentStore(projects.database).publish('scripts', manifest)
    projects.jobs.queue.resources.configure_pool('scripts', executor='podman',
        capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    applied = workspaces.apply_script(project, 'owner', workspace['id'], version=1, base_revision=workspace['base_revision'],
        name='program', configuration=config, request_key='apply')
    assert applied['status'] == 'accepted', applied
    saved = workspaces.save(project, 'owner', workspace['id'], version=applied['workspace_version'],
        changes={'private.txt': 'not part of this program'}, request_key='private')
    args = {'version': saved['version'], 'script_request': applied['script_request'], 'budget': {
        'rss_bytes': 256 * 1024**2, 'cpu_count': 1, 'wall_time_s': 20., 'cpu_time_s': 20.},
        'environment': {'id': 'scripts', 'revision': 1}, 'request_key': 'run'}
    import aps_app.projects.service as service_module
    monkeypatch.setattr(service_module, 'MissionPlanner', lambda *_args, **_kwargs: pytest.fail('plain admission rebuilt the same catalogue'))
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        workspaces.submit_script(project, 'owner', workspace['id'], **{**args, 'budget': {'rss_bytes': -1}, 'request_key': 'bad-budget'})
    assert projects.jobs.list() == []
    response = workspaces.submit_script(project, 'owner', workspace['id'], **args)
    job = projects.jobs.get(response['job_id'])
    request = projects.jobs.read_request(job)
    assert request['operation'] == 'run_script' and request['provenance']['experiment_revision']['revision'] == applied['revision']
    assert request['execution_requirements']['executor'] == 'podman'
    updated = workspaces.save(project, 'owner', workspace['id'], version=saved['version'],
        changes={'main.py': 'unfinished('}, request_key='after-acceptance')
    assert workspaces.submit_script(project, 'owner', workspace['id'], **args) == response
    assert len(projects.jobs.list()) == 1
    assert digest(projects.jobs.read_request(job)) == digest(request)
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        workspaces.submit_script(project, 'owner', workspace['id'], **{**args, 'version': updated['version'], 'request_key': 'new'})


def test_explicitly_restricted_project_catalogue_is_not_expanded_by_queue(rig):
    projects, workspaces, project, workspace, config = rig
    projects.jobs = JobManager(projects.store, plugins=projects.plugins, queue_store=SQLQueueStore(projects.database))
    applied = workspaces.apply_script(project, 'owner', workspace['id'], version=1, base_revision=workspace['base_revision'],
        name='program', configuration=config, request_key='apply')
    projects.plugins = ()
    with pytest.raises(PlannerError, match='OPERATION_UNAVAILABLE'):
        projects.submit(project, 'work', 'owner', revision=applied['revision'], operation='run_script',
            object_name='program', attributes={}, request_key='restricted')
    assert projects.jobs.list() == []
