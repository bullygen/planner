"""Run context stays tied to a published revision and never labels registry as calls."""

from aps_app.jobs.worker import run_worker

from .test_project_http import clients as clients  # noqa: PLC0414


def test_run_context_has_actual_outputs_and_obeys_full_input_scope(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': 'Run context'}).json()
    url = '/api/v1/projects/' + created['project_id']
    revision = created['revision']
    assert owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'work'}).status_code == 200
    for entity in [
        {'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 4}},
        {'type': 'PipelineDefinition', 'name': 'flow', 'profile': {'type': 'EngineProfile', 'name': 'selected'},
         'steps': {'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}},
    ]:
        accepted = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': entity})
        assert accepted.status_code == 200, accepted.text
        revision = accepted.json()['revision']
    submitted = owner.post(url + '/branches/work/jobs', headers={'Idempotency-Key': 'context'}, json={
        'revision': revision, 'operation': 'run_pipeline', 'object_name': 'flow', 'attributes': {'bindings': {'input': 'input'}}}).json()
    job = submitted['job_id']
    assert owner.get(url + '/branches/work/runs').json()['runs'][0]['id'] == job
    assert owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'comparison'}).status_code == 200
    assert owner.get(url + '/branches/comparison/runs').json()['runs'] == []
    listed = owner.get(url + '/branches/comparison/runs?all_branches=true').json()['runs']
    assert [(row['id'], row['branch_id']) for row in listed] == [(job, 'work')]
    assert owner.get(url + '/jobs/' + job + '/context').json()['engine_usage'] == 'NOT_PUBLISHED'
    run_worker(app.state.store.root, once=True, job_id=job)
    context = owner.get(url + '/jobs/' + job + '/context').json()
    assert context['manifest']['provenance']['experiment_revision']['revision'] == revision
    assert context['result']['data']['steps']['read']['output']['value'] == {'value': 4}
    assert context['engine_usage'] == 'PER_ENGINE_CALLS_NOT_RECORDED' and context['registry']
    assert context['outputs'] and context['measurement_reference'] is None
    assert context['input_project']['items']['input']['data'] == {'value': 4}
    assert users['stranger'].get(url + '/branches/work/runs').status_code == 404
    assert owner.put(url + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/input']}).status_code == 200
    assert users['editor'].get(url + '/branches/work/runs').status_code == 403
    assert users['editor'].get(url + '/jobs/' + job + '/context').status_code == 403


def test_training_weights_require_full_access_to_the_selected_branch(clients):
    _, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': 'Training outputs'}).json()
    root = '/api/v1/projects/' + created['project_id']
    revision = created['revision']
    address = root + '/branches/main/training-results'
    params = {'revision': revision, 'graph': 'training', 'step': 'train'}
    response = owner.get(address, params=params)
    assert response.status_code == 200, response.text
    assert response.json() == {'results': [], 'next_offset': None}
    assert users['stranger'].get(address, params=params).status_code == 404
    owner.put(root + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/input']})
    assert users['editor'].get(address, params=params).status_code == 403
    assert owner.get(root + '/branches/absent/training-results', params=params).status_code == 404
    assert owner.get(address, params=dict(params, revision='absent')).status_code == 404
