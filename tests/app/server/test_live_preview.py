"""Private live projections for a board and an editor using their ordinary project files."""
from copy import deepcopy
from difflib import SequenceMatcher
import json
from astropy import units as u

import pytest
from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app


@pytest.fixture
def live(tmp_path, database, monkeypatch):
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    for user in ('observer', 'colleague'):
        app.state.auth.create_user(user, 'workspace-preview-password', 'admin')
    with TestClient(app) as owner, TestClient(app) as colleague:
        for client, user in ((owner, 'observer'), (colleague, 'colleague')):
            login = client.post('/api/session/login', json={'username': user, 'password': 'workspace-preview-password'}).json()
            client.headers['x-csrf-token'] = login['csrf_token']
        yield app, owner, colleague


def opened(live, snapshot=None, *, created=None):
    app, owner, other = live
    if created is None:
        created = owner.post('/api/v1/projects', json={'example': snapshot}).json()
    root = '/api/v1/projects/' + created['project_id']
    discovery = root + '/branches/' + created['branch_id'] + '/live-preview'
    query = {'graph_name': created['graph']}
    assert owner.get(discovery, params=query).status_code == 204
    ws = owner.post(root + '/workspaces', json={'branch_id':created['branch_id'],'revision':created['revision'],
                                                'graph_name':created['graph']}).json()
    pair = owner.get(discovery, params=query).json()
    assert pair == {'workspace_id':ws['id'], 'graph_name':created['graph'], 'head_commit':ws['head_commit'],
                    'base_revision':created['revision']}
    context = {k:v for k,v in pair.items() if k != 'workspace_id'}
    path = root+'/workspaces/'+ws['id']
    return created, path, context


def test_private_editor_preview_preserves_both_stores_and_orders_clients(live, monkeypatch):
    app, owner, other = live
    created, ws, context = opened(live, 'S02')
    url = ws + '/live-preview'
    project = created['project_id']
    service = app.state.project_service
    original = owner.get(ws+'/file', params={'path':'world.py'}).json()['text']
    edit = original.replace('1000.0 * u.Jy', '1.8 * u.kJy') + '\n# Local observation\n'
    assert edit != original
    ask = {**context, 'side':'board','after':0}
    assert owner.get(url, params=ask).status_code == 204
    assert other.get(url, params=ask).status_code in (403,404)
    from aps_app.db.schema import projects, jobs
    from sqlalchemy import func, select
    def state():
        with service.database.transaction() as connection:
            events = connection.execute(select(projects.c.event_cursor).where(projects.c.id==project)).scalar_one()
            count = connection.execute(select(func.count()).select_from(jobs)).scalar_one()
        return events, count, owner.get(ws).json()['version']
    start = state()
    def send(seq, files=None, **extra):
        return owner.post(url,json={**context,'side':'editor','client_id':'one','seq':seq, **({'files':files} if files is not None else {}), **extra})
    broken = send(1, {'world.py':edit+'('}).json()
    assert broken['status'] == 'incomplete' and broken['code'][:4].isdigit()
    assert owner.get(url, params=ask).json()['code'] == broken['code']
    assert send(1, {'world.py':edit+'('}).json() == broken
    accepted = send(3, {'world.py':edit})
    assert accepted.status_code == 200, accepted.text
    result = owner.get(url, params=ask).json()
    assert result['status']=='ready' and result['cursor']==accepted.json()['cursor']
    model = result['worlds']['world']['models']['spacecraft-demo']
    parameters = model['snapshot']['config']['science']['radiometer']['parameter_registry']['parameters']
    sefd = next(row for row in parameters if row['parameter_id'] == 'sefd')
    assert (sefd['value'] * u.Unit(sefd['unit'])).to_value(u.Jy) == pytest.approx(1800., rel=1e-14)
    assert result['files']['world.py'] == edit and result['worlds']['world']['path'] == 'world.py'
    assert result['graph_path'] == 'main.py'
    assert result['graph']['type']=='PipelineDefinition'
    assert owner.get(url,params={**ask,'after':result['cursor']}).status_code==204
    assert send(2, {'world.py':original}).json()['cursor']==result['cursor']
    assert send(3, {'world.py':edit}).json()['cursor']==result['cursor']
    assert send(5, clear=True, client_id='second').status_code==409
    assert owner.post(url,json={**context,'graph_name':'other','client_id':'one','seq':6,'side':'editor','clear':True}).status_code==409
    assert send(4, {'not-declared.py':'raise AssertionError()'}).status_code==400
    assert send(7, clear=True).json()['status']=='clear'
    assert owner.get(url,params={**ask,'after':result['cursor']}).json()['status']=='clear'
    # JSON.stringify in Chromium sends integral floats as integers, including unchanged frequencies.
    def browser_number(value):
        number = float(value)
        return int(number) if number.is_integer() else number
    fields = json.loads(json.dumps(result['worlds']['world']), parse_float=browser_number)
    board = {key: fields[key] for key in ('world', 'models')}
    parameters = board['models']['spacecraft-demo']['snapshot']['config']['science']['radiometer']['parameter_registry']['parameters']
    next(p for p in parameters if p['parameter_id']=='sefd').update(value=1650, unit='Jy')
    owner.post(url,json={**context,'side':'board','client_id':'board','seq':1,'board':{'worlds':{'world':board}}}).raise_for_status()
    proposal = owner.get(url, params={**context,'side':'editor','after':0}).json()
    projected = proposal['files']['world.py']
    grid = next(line for line in original.splitlines() if "'edges_hz': world.frequency_edges(" in line)
    assert grid in projected
    assert "'sefd': 1650.0 * u.Jy" in projected
    assert projected == original.replace("'sefd': 1000.0 * u.Jy", "'sefd': 1650.0 * u.Jy")
    changes = [list(op[1:]) for op in SequenceMatcher(None, original.split('\n'), projected.split('\n')).get_opcodes() if op[0] != 'equal']
    assert proposal['line_changes']['world.py'] == changes

    # The goals table sends observations, with no draft for the underlying detector.
    board['models'] = {}
    board['world']['data']['observations'][0]['duration_s'] = 6
    owner.post(url,json={**context,'side':'board','client_id':'board','seq':2,'board':{'worlds':{'world':board}}}).raise_for_status()
    preview = owner.get(url, params={**context,'side':'editor','after':proposal['cursor']}).json()['files']['world.py']
    assert 'world.observe_goals(' in preview
    assert preview.count("'exposure': 6.0 * u.s") == 1
    assert preview.count("'exposure': 4.0 * u.s") == 2
    assert state()==start
    assert owner.get(ws+'/file', params={'path':'world.py'}).json()['text']==original
    assert owner.get(ws).json()['current_project_revision']==created['revision']

    from aps_app.workspaces.editing import live_preview
    with monkeypatch.context() as clock:
        clock.setattr(live_preview, 'TTL', 0)
        assert send(8, {'world.py':edit}).json()['status'] == 'ready'
        expired = owner.get(url, params=ask).json()
        assert expired['status'] == 'clear' and 'files' not in expired
    root = '/api/v1/projects/' + project
    branch = root + '/branches/' + created['branch_id']
    note = {'type':'DataProduct', 'name':'observation-note', 'format_id':'json', 'data':{'observer':'colleague'}}
    revised = owner.post(branch + '/configure', json={'base_revision':created['revision'], 'entity':note})
    assert revised.status_code == 200, revised.text
    stale = owner.get(url, params=ask)
    assert stale.status_code == 409 and stale.json()['details']['accepted_graph'] == created['graph']
    assert stale.json()['details']['current_revision'] == revised.json()['revision']


def test_board_preview_uses_personal_text_and_shared_physical_roles(live):
    from tests.app.fixtures.sunshade import paired_project

    app,owner,_=live
    user = owner.get('/api/session').json()['user']['user_id']
    created,ws,context=opened(live, created=paired_project(app.state.project_service, user))
    url=ws+'/live-preview'
    def read(name):
        return owner.get(ws+'/file',params={'path':name}).json()['text']
    original=read('reference_world.py')
    main=read('main.py')
    source=original.replace('horizon_s=88.0','horizon_s=89.0')+'\n# My calibration\ndef notebook_analysis():\n    return 17\n'
    edit=owner.post(ws+'/files',json={'version':owner.get(ws).json()['version'],'changes':{'reference_world.py':source}},
                    headers={'Idempotency-Key':'private-notebook'}).json()
    assert edit['status']=='saved'
    context['head_commit']=edit['code_commit']
    common={**context,'client_id':'ide','side':'editor','seq':1}
    shared=read('telescope.py')
    changed=shared.replace("'safety_buffer_deg': 0.05", "'safety_buffer_deg': 0.075", 1)
    assert changed!=shared
    assert owner.post(url,json={**common,'files':{'telescope.py':changed}}).json()['status']=='ready'
    found=owner.get(url,params={**context,'side':'board','after':0}).json()
    assert set(found['worlds'])=={'world','reference'}
    for role in found['worlds'].values():
        model=next(iter(role['models'].values()))
        assert model['snapshot']['config']['orientation']['safety_buffer_deg']==0.075
    assert found['files']['telescope.py']==changed
    assert found['worlds']['reference']['path']=='reference_world.py'
    # Start the independent board edit at its personal Git base.
    assert owner.post(url,json={**common,'seq':2,'clear':True}).json()['status']=='clear'
    assert owner.post(url,json={**common,'seq':3,'files':{'telescope.py':shared}}).status_code==200
    baseline=owner.get(url,params={**context,'side':'board','after':0}).json()
    reference=deepcopy(baseline['worlds']['reference'])
    assert reference['world']['data']['horizon_s'] == 89.
    # The board knows the published horizon. Only its changed ID should reach Monaco.
    reference['world']['data']['horizon_s'] = 88.
    reference['world']['data']['system_id']='reference-laboratory'
    sent=owner.post(url,json={**context,'client_id':'board','seq':1,'side':'board','board':{'worlds':{'reference':reference}}})
    assert sent.status_code==200,sent.text
    suggestions=owner.get(url,params={**context,'side':'editor','after':0}).json()['files']
    assert set(suggestions)=={'reference_world.py'}
    assert 'reference-laboratory' in suggestions['reference_world.py'] and '# My calibration' in suggestions['reference_world.py']
    assert 'return 17' in suggestions['reference_world.py'] and 'horizon_s=89.0' in suggestions['reference_world.py']
    reference['world']['data']['horizon_s'] = 91.
    conflict=owner.post(url,json={**context,'client_id':'board','seq':2,'side':'board','board':{'worlds':{'reference':reference}}})
    assert conflict.json()['status']=='incomplete'
    refusal=owner.get(url,params={**context,'side':'editor','after':sent.json()['cursor']}).json()
    assert 'обоих окнах' in refusal['message'] and 'files' not in refusal
    assert read('reference_world.py')==source and read('main.py')==main and read('telescope.py')==shared


def test_membership_revocation_and_disconnection_release_the_personal_preview(live):
    _, owner, colleague = live
    created, ws, context = opened(live, 'S02')
    root = '/api/v1/projects/' + created['project_id']
    member = root + '/members/colleague'
    owner.put(member, json={'role':'editor'}).raise_for_status()
    notebook = colleague.post(root + '/workspaces', json={'branch_id':created['branch_id'],
                              'revision':created['revision'], 'graph_name':created['graph']}).json()
    path = root + '/workspaces/' + notebook['id']
    url = path + '/live-preview'
    pair = {**context, 'head_commit':notebook['head_commit']}
    read = {**pair, 'side':'board', 'after':0}
    assert owner.get(url, params=read).status_code == 404
    assert colleague.get(ws + '/live-preview',params={**read,**context}).status_code == 404
    text = colleague.get(path + '/file', params={'path':'main.py'}).json()['text']
    changed = text.replace('planner.infer(measure)', 'planner.infer(execute)')
    assert changed != text
    data = {**pair,'side':'editor','client_id':'colleague','seq':1,'files':{'main.py':changed}}
    assert colleague.post(url,json=data).json()['status'] == 'ready'
    result = colleague.get(url,params=read).json()
    assert result['graph']['steps']['estimate']['obj'] == '@execute'
    assert result['files']['main.py'] == changed
    owner.delete(member).raise_for_status()
    assert colleague.get(url, params=read).status_code == 404
    owner.put(member, json={'role':'editor'}).raise_for_status()
    cleared = colleague.get(url, params={**read,'after':result['cursor']}).json()
    assert cleared['status'] == 'clear' and 'files' not in cleared
    assert colleague.post(url,json={**data,'seq':2}).json()['status'] == 'ready'
    colleague.post(path+'/disconnect').raise_for_status()
    closed = colleague.get(url, params=read).json()
    assert closed['status'] == 'clear' and 'files' not in closed


def test_sunshade_personal_preview_keeps_one_model_and_six_steps(live):
    _, owner, _ = live
    created, ws, context = opened(live, 'S08')
    url = ws + '/live-preview'
    text = owner.get(ws + '/file', params={'path': 'world.py'}).json()['text']
    changed = text.replace('[-1.025, 4.0, 0.0]', '[-1.025, 3.25, 0.0]')
    assert changed != text
    sent = owner.post(url, json={**context, 'side': 'editor', 'seq': 1, 'client_id': 'screen-ide',
                                 'files': {'world.py': changed}})
    assert sent.json()['status'] == 'ready', sent.text
    result = owner.get(url, params={**context, 'side': 'board', 'after': 0}).json()
    assert set(result['worlds']) == {'world'}
    assert set(result['graph']['steps']) == {'program', 'schedule', 'check', 'execute', 'measure', 'estimate'}
    assert result['worlds']['world']['path'] == 'world.py'
    model, = result['worlds']['world']['models'].values()
    panels = model['snapshot']['config']['soap_payload']['geometry']['polygons']['parameters']
    assert [face['position'][1] for face in panels[:2]] == [-2., 3.25]
    assert owner.get(ws + '/file', params={'path': 'world.py'}).json()['text'] == text
    assert owner.get(ws).json()['current_project_revision'] == created['revision']
