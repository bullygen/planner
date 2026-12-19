"""UI budgets/environments describe real admission and preserve accepted requests."""

from copy import deepcopy

from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.jobs.queue.resource_policy import policy_status, update_policy
from aps_app.jobs.worker import run_worker

from planner import MissionPlanner
from planner.domain import MissionProject

from .test_environments import reseal
from .test_project_http import clients as clients  # noqa: PLC0414


def publish_current(app):
    with MissionPlanner(MissionProject(name='selected-runtime'),
            plugins=app.state.jobs.registry.application_plugins(), artifact_store=app.state.store) as planner:
        manifest = export_environment(planner=planner, allow_checkout=True)
    registry = EnvironmentStore(app.state.jobs.queue.database)
    registry.publish('approved', manifest, label='Approved runtime')
    return registry, manifest


def test_run_options_report_actual_policy_and_metadata_compatibility(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    url = '/api/v1/projects/' + created['project_id']
    registry, manifest = publish_current(app)
    foreign = deepcopy(manifest)
    foreign['software']['packages']['foreign-package-not-installed'] = '1.0'
    registry.publish('foreign', reseal(foreign))
    registry.publish('off', manifest, enabled=False)
    response = owner.get(url + '/run-options')
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['capacity_reserved'] is False
    rows = {row['id']: row for row in result['environments']}
    assert rows['approved']['available'] and rows['approved']['revision'] == 1
    assert rows['foreign']['reason'] == 'different_runtime' and not rows['foreign']['available']
    assert rows['off']['reason'] == 'disabled'
    assert 'source_sha256' not in response.text and 'software' not in response.text and 'executor' not in result
    assert users['stranger'].get(url + '/run-options').status_code == 404
    policy = policy_status(app.state.store.root)
    limits = result['budget']['limits']['worker']
    assert limits['rss_bytes'] <= policy['ceilings']['worker']['rss_bytes']
    assert limits['cpu_count'] <= policy['ceilings']['worker']['cpu_count']
    policies = deepcopy(policy['policies'])
    policies['worker']['wall_time_s'] = 17
    update_policy(app.state.store.root, policies, policy['revision'])
    updated = owner.get(url + '/run-options').json()
    assert updated['budget']['limits']['worker']['wall_time_s'] == 17
    assert updated['budget']['revision'] != result['budget']['revision']
    assert owner.get(url + '/runtime-catalogue').json()['budget_max']['wall_time_s'] == 17
    assert app.state.jobs.list() == []


def test_trainer_pool_compatibility_is_visible_before_submission(clients):
    from aps_app.jobs.queue.resources import ResourceStore
    app, users = clients
    owner = users['owner']
    url = '/api/v1/projects/' + owner.post('/api/v1/projects', json={}).json()['project_id'] + '/run-options'
    pools = ResourceStore(app.state.jobs.queue.database)
    capacity = {'cpu_count': 1, 'rss_bytes': 1024**3, 'max_jobs': 1}
    assert owner.get(url).json()['current']['trainer_pool'] == 'unconfigured'
    pools.configure_pool('test', capacity=capacity, kinds=['worker'])
    assert owner.get(url).json()['current']['trainer_pool'] == 'no_match'
    pools.configure_pool('test', expected_revision=1, capacity=capacity, kinds=['trainer'])
    assert owner.get(url).json()['current']['trainer_pool'] == 'configured'


def test_http_budget_and_environment_survive_policy_change_and_lost_acknowledgement(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    registry, manifest = publish_current(app)
    assert owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'work'}).status_code == 200
    for entity in ({'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 7}},
            {'type': 'PipelineDefinition', 'name': 'graph', 'profile': {'type': 'EngineProfile', 'name': 'explicit'},
             'steps': {'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}}):
        accepted = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': entity})
        assert accepted.status_code == 200, accepted.text
        revision = accepted.json()['revision']
    budget = {'wall_time_s': 20, 'cpu_time_s': 20, 'rss_bytes': 256 * 1024**2,
              'cpu_count': 1, 'simulator_calls': 0, 'cancel_grace_s': 1}
    body = {'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
            'attributes': {'bindings': {'input': 'input'}, 'compute_budget': budget},
            'environment': {'id': 'approved', 'revision': 1}}
    headers = {'Idempotency-Key': 'browser-uncertain-response'}
    accepted = owner.post(url + '/branches/work/jobs', json=body, headers=headers)
    assert accepted.status_code == 200, accepted.text
    job = accepted.json()['job_id']
    registry.publish('approved', manifest, expected_revision=1, enabled=False)
    policy = policy_status(app.state.store.root)
    policies = deepcopy(policy['policies'])
    policies['worker']['wall_time_s'] = 10
    update_policy(app.state.store.root, policies, policy['revision'])
    receipt = owner.get(url + '/submissions', params={'request_key': headers['Idempotency-Key']})
    assert receipt.json()['job_id'] == job
    assert owner.post(url + '/branches/work/jobs', json=body, headers=headers).json()['job_id'] == job
    changed = owner.post(url + '/branches/work/jobs', json={**body, 'attributes': {'bindings': {}}}, headers=headers)
    assert changed.status_code == 409 and changed.json()['code'] == '0491_IDEMPOTENCY_CONFLICT'
    assert len(app.state.jobs.list()) == 1
    assert owner.get(url + '/jobs/' + job).json()['compute_budget'] == budget
    run_worker(app.state.store.root, once=True, job_id=job)
    state = owner.get(url + '/jobs/' + job).json()
    assert state['status'] == 'COMPLETE', state
    assert state['compute_budget'] == budget
    published = owner.get(url + '/jobs/' + job + '/result').json()
    assert published['manifest']['provenance']['environment']['revision'] == 1
    assert published['result']['data']['steps']['read']['output']['value'] == {'value': 7}
    assert users['stranger'].get(url + '/jobs/' + job).status_code == 404


def test_local_script_sandbox_does_not_need_a_registered_image(clients, monkeypatch):
    _, users = clients
    owner = users['owner']
    url = '/api/v1/projects/' + owner.post('/api/v1/projects', json={}).json()['project_id'] + '/run-options'
    for mode in ('sandbox', 'docker', 'podman'):
        monkeypatch.setenv('APS_SCRIPT_EXECUTOR', mode)
        options = owner.get(url).json()
        assert options['environments'] == []
        assert options['current']['script_sandbox'] is (mode == 'sandbox')
