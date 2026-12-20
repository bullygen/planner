import base64
import json
from functools import partial

import pytest
from aps_app.projects.code.managed import generate

from planner.domain import PipelineDefinition

from .test_mcp import call, conflict, endpoint, rpc
from .test_mcp_workspace import complete, issue

__all__ = ['endpoint']


@pytest.fixture
def sandbox(monkeypatch):
    monkeypatch.setenv('APS_SCRIPT_EXECUTOR', 'sandbox')


def test_editor(endpoint):
    _, client, project, token = endpoint
    do = partial(call, client, token)
    base = project['revision']
    do('write.branch', revision=base, branch_id='work', request_key='fork')
    entity = dict(type='DataProduct', name='input', format_id='fixture', data={'value': 17})
    rev = do('write.configuration', branch_id='work', base_revision=base, entity=entity, request_key='config')['revision']
    client.put('/api/v1/projects/' + project['project_id'] + '/visibility', json={'version': 0, 'revision': rev}).raise_for_status()
    assert 'fixture' in do('read.snapshot', revision=rev)['content']
    draft = conflict(client, token, 'write.configuration', branch_id='work', base_revision=base, entity=entity, request_key='draft')['draft_id']
    assert 'fixture' in str(do('read.project_draft', draft_id=draft))
    graph = PipelineDefinition(name='verified', steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    binding = {'input': 'input'}
    assert 'inspect' in do('validate.workflow_preview', branch_id='work', revision=rev, entity=graph, bindings=binding)['source_text']
    text = '# local note\n' + generate(graph).text
    saved = do('write.source', branch_id='work', base_revision=rev, object_name='verified', source_text=text, bindings=binding, request_key='save')
    rev = saved['revision']
    args = dict(branch_id='work', revision=rev, object_name='verified')
    assert text == do('read.source', **args)['content']
    assert 'input' in str(do('read.bindings', **args))
    proposed = do('write.proposal', branch='work', revision=rev, title='proposal', request_key='propose')
    assert 'input' in str(do('query.review_diff', identity=proposed['id']))
    job = do('submit.operation', **args, operation='run_pipeline', attributes={'bindings': binding}, request_key='launch')['job_id']
    for uri in ['aps://catalogue', 'aps://project', 'aps://document?identifier=tutorials%2Fscenarios%2FS05%2Fmain.py', 'aps://runs/' + job]:
        result = rpc(client, token, 'resources/read', {'uri': uri}).json()
        assert 'result' in result, result
        data = json.loads(result['result']['contents'][0]['text'])
        assert data['data'] and data['trace_id']
        assert rpc(client, {'token': 'revoked'}, 'resources/read', {'uri': uri}).status_code == 401
    assert do('cancel.job', job_id=job, expected_version=0, request_key='cancel')['status'] == 'CANCELLED'


def test_world(endpoint):
    app, client, _, _ = endpoint
    project = client.post('/api/v1/projects', json={'example': 'S02'}).raise_for_status().json()
    token = issue(client, project, ['read', 'edit'])
    do = partial(complete, client, token)
    root = '/api/v1/projects/' + project['project_id']
    item = client.get(root + '/branches/work').json()['project']['items'][project['world']]
    options = dict(branch_id='work', revision=project['revision'])
    assert 'def make_world' in do('validate.world_preview', **options, entity=item)['source_text']
    from tests.fixtures.antenna_input import custom_network
    entity = custom_network(client.get('/api/catalogue').json())
    created = do('write.configuration', branch_id='work', base_revision=project['revision'], entity=entity, request_key='network')
    assert do('read.input_schema', branch_id='work', revision=created['revision'], object_name=entity['name'])['objects']
    options['revision'] = created['revision']
    assert do('read.library', collection='S02')['profiles']
    ws = do('write.workspace', **options)
    file = call(client, token, 'read.file', workspace_id=ws['id'], path='main.py')
    shared = client.post(root + '/workspaces/' + ws['id'] + '/selection', headers={'Idempotency-Key': 'explicit'},
        json={'share': True, 'version': ws['version'], 'base_revision': options['revision'], 'path': 'main.py', 'sha256': file['sha256'],
              'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 1}}}).raise_for_status().json()
    assert do('read.selection', workspace_id=ws['id'], selection_id=shared['request_id'])['current']


def test_preparation(sandbox, endpoint):
    from aps_app.jobs.worker import run_worker

    from tests.app.server.test_generators import source
    from tests.app.server.test_prepared_inputs import SCHEMA, output_program, project_source
    app, client, project, token = endpoint
    do = partial(complete, client, token)
    base = project['revision']
    do('write.branch', revision=base, branch_id='work', request_key='branch')
    ws = do('write.workspace', branch_id='work', revision=base)
    use = partial(call, client, token, workspace_id=ws['id'])
    description, files = source()
    files['main.py'] = project_source(description, files['main.py'])
    for name in ['left.py', 'right.py']:
        files[name] = output_program(files[name], "{'world': entities[0]['name']}")
    saved = use('write.files', version=ws['version'], changes=files, request_key='files')
    config = dict(files=list(files), entrypoint='left.py', argv=[], environment={}, inputs={},
        outputs={'project': {'path': 'prepared.json', 'media_type': 'application/json', 'max_bytes': 65536, 'json_schema': SCHEMA}},
        seed=7, network='none', disk_bytes=8 * 1024**2, log_bytes=4096)
    accepted = use('write.script', version=saved['version'], base_revision=base, name='prepare', configuration=config, request_key='apply')
    version = accepted['workspace_version']
    job = use('submit.script', version=version, script_request=accepted['script_request'], request_key='run',
              budget={'cpu_count': 1, 'rss_bytes': 384 * 1024**2, 'wall_time_s': 20., 'cpu_time_s': 20.})['job_id']
    run_worker(app.state.store.root, once=True, job_id=job)
    row = use('monitor.workspace_job', job_id=job)
    assert row['status'] == 'COMPLETE', row
    output = use('read.script_output', job_id=job, name='project')
    assert json.loads(base64.b64decode(output['base64']))['entities'][0]['data']['width_m'] == 1.5
    current = use('read.workspace')
    options = dict(version=current['version'], base_revision=current['base_revision'], job_id=job, output_name='project', request_key='preview')
    preview = use('write.preparation_preview', **options)
    assert preview['request_id'] == use('write.preparation_preview', **options)['request_id']
    assert 'left' in str(use('read.preparation', preview_id=preview['request_id']))
    adopted = use('write.preparation_apply', version=current['version'], preview_id=preview['request_id'], request_key='accept')
    assert adopted['status'] == 'accepted'
    current = use('read.workspace')
    args = dict(object_name='left', base_revision=current['base_revision'])
    assert 'left-width' in use('read.parameters', **args)['parameters']
    settings = use('read.generator', **args)
    from aps_app.projects.catalogue.manifest import export_environment
    settings['execution']['runtime_digest'] = export_environment()['digest']
    changed = use('write.generator', **args, version=current['version'], execution=settings['execution'] | {'seed': 8}, request_key='settings')
    assert changed['status'] == 'saved', changed
    version = use('read.workspace')['version']
    assert use('write.parameters', **args, version=version, values={'left-width': 3.5}, request_key='width')['status'] == 'saved'



def test_trial_is_an_isolated_script_and_never_a_full_run(sandbox, endpoint):
    from aps_app.jobs.worker import run_worker

    from .test_mcp import request
    app, client, project, key = endpoint
    base = project['revision']
    do = partial(call, client, key)
    do('write.branch', revision=base, branch_id='lab', request_key='fork')
    ws = do('write.workspace', branch_id='lab', revision=base)
    use = partial(do, workspace_id=ws['id'])
    program = "from pathlib import Path\nPath('result.json').write_text('17')\n"
    saved = use('write.files', version=ws['version'], changes={'main.py': program}, request_key='save')
    config = dict(files=['main.py'], entrypoint='main.py', argv=[], environment={}, inputs={},
        outputs={'answer': {'path': 'result.json', 'media_type': 'application/json', 'max_bytes': 1024, 'json_schema': {'type': 'integer'}}},
        seed=7, network='none', disk_bytes=8 * 1024**2, log_bytes=4096)
    accepted = use('write.script', version=saved['version'], base_revision=base, name='analysis', configuration=config, request_key='apply')
    args = dict(version=accepted['workspace_version'], script_request=accepted['script_request'])
    for token, budget, code in [(issue(client, project, ['read']), {}, 'TOKEN_SCOPE'), (key, {'wall_time_s': 999}, 'COMPUTE_BUDGET_INVALID')]:
        denied = request(client, token, 'execute.trial', workspace_id=ws['id'], request_key='over', budget=budget, **args)
        assert denied['isError'] and code in denied['structuredContent']['code']
    assert use('monitor.workspace_jobs')['jobs'] == []
    job = use('execute.trial', request_key='trial', **args)
    assert job['trial'] and job == use('execute.trial', request_key='trial', **args)
    run_worker(app.state.store.root, once=True, job_id=job['run_id'])
    assert use('monitor.workspace_job', job_id=job['run_id'])['status'] == 'COMPLETE'
    page = use('read.script_output', job_id=job['run_id'], name='answer')
    assert base64.b64decode(page['base64']) == b'17'
