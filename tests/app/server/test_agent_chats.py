import asyncio
import json

import httpx
import pytest
from threading import Event, Thread

from .test_ollama import endpoint

__all__ = ['endpoint']


def create(client, base, scopes=None, key='chat', tool_names=None):
    project = base.split('/')[4]
    root = base.removesuffix('/ollama') + '/chats'
    selected = client.get('/api/v1/projects/' + project + '/branches/main').json()
    settings = {'branch_id': 'main', 'profile': 'lab', 'model': 'test:small', 'digest': 'b' * 64,
                'scopes': scopes or ['read']}
    if tool_names is not None:
        settings['tool_names'] = tool_names
    response = client.post(root, json=settings, headers={'idempotency-key': key})
    assert response.status_code == 200, response.text
    chat = response.json()
    context = {'project_id': project, 'branch_id': 'main', 'revision': selected['revision'], 'space': 'knowledge'}
    return root, chat, context


def test_personal_persisted_chat_uses_tools_and_recovers_the_same_reply(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base)
    assert create(client, base)[1]['id'] == chat['id']
    url = root + '/' + chat['id']
    kwargs = {'json': {'version': 1, 'prompt': 'Найди хеш списка туториалов.', 'context': context},
              'headers': {'idempotency-key': 'ask'}}
    response = client.post(url + '/turns', **kwargs)
    assert response.status_code == 200, response.text
    saved = response.json()
    turn, = saved['turns']
    assert turn['status'] == 'COMPLETE', turn
    assert turn['tools'][0]['tool'] == 'read_document' and len(turn['answer']) == 64
    assert turn['tools'][0]['receipt']['sha256'] == turn['answer']
    replies = [body for endpoint, _, body in provider.calls if endpoint == '/api/chat']
    compact = json.loads(replies[-1]['messages'][-1]['content'])
    assert compact['sha256'] == turn['answer'] and 'response_sha256' not in compact
    assert compact['content'] and compact['next_offset'] == 1
    assert all(v['prompt_eval_count'] is None for v in turn['usage'])
    before = len(provider.calls)
    assert client.post(url + '/turns', **kwargs).json() == saved
    assert client.get(url).json() == saved and len(provider.calls) == before
    duplicate = client.post(url + '/turns', json=kwargs['json'] | {'prompt': 'Another question'}, headers=kwargs['headers'])
    assert duplicate.json()['code'] == '0491_IDEMPOTENCY_CONFLICT'
    assert client.get(root, params={'branch_id': 'main'}).json()['chats'][0]['id'] == chat['id']
    closed = client.post(url + '/close', json={}).json()
    assert closed['turns'][0]['answer'] == turn['answer']
    assert client.post(url + '/turns', json=kwargs['json'] | {'version': closed['version']},
                       headers={'idempotency-key':'after-close'}).json()['code'] == '0029_AGENT_SESSION_LIMIT'
    assert all(c['revoked'] for c in client.get('/api/v1/tokens').json())


def test_revoked_scope_and_cancellation_prevent_followup_tools(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base)
    url = root + '/' + chat['id']
    entered, resume = Event(), Event()
    provider.wait = (entered, resume)
    result = {}
    def ask():
        result['reply'] = client.post(url + '/turns', headers={'idempotency-key':'slow'},
            json={'version': 1, 'prompt': 'read docs', 'context': context})
    runner = Thread(target=ask)
    runner.start()
    try:
        assert entered.wait(6)
        turn = client.get(url).json()['turns'][-1]
        assert turn['status'] == 'RUNNING'
        cancelled = client.post(url + '/turns/' + turn['id'] + '/cancel', json={}).json()
        assert cancelled['turns'][0]['status'] == 'CANCELLED'
        assert all(t['revoked'] for t in client.get('/api/v1/tokens').json())
    finally:
        resume.set()
        runner.join(10)
    assert result['reply'].json()['turns'][0]['status'] == 'CANCELLED'
    assert len([call for call in provider.calls if call[0] == '/api/chat']) == 1
    assert not client.get(url).json()['turns'][0]['tools']


def test_chat_rejects_other_branch_context_or_tool_outside_scope(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base)
    url = root + '/' + chat['id'] + '/turns'
    payload = {'version':1,'prompt':'read docs','context':context}
    assert client.post(url, json=payload | {'context':context | {'revision':'wrong'}},
        headers={'idempotency-key':'bad'}).json()['code'] == '0017_AGENT_CONTEXT_STALE'
    provider.mode = 'write'
    turn = client.post(url, json=payload, headers={'idempotency-key':'refuse'}).json()['turns'][0]
    assert turn['status'] == 'FAILED' and turn['error'] == '0783_OLLAMA_TOOL_INVALID' and not turn['tools']
    assert 'propose_patch' not in json.dumps([x[2]['tools'] for x in provider.calls if x[0] == '/api/chat'])


def test_permitted_fork_has_a_server_owned_key_and_is_not_reexecuted_on_retry(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base, ['read','fork'])
    provider.mode = 'fork'
    args = {'json': {'version':chat['version'],'prompt':'Создай ветвь', 'context': context},
            'headers': {'idempotency-key':'one-fork'}}
    result = client.post(root + '/' + chat['id'] + '/turns', **args).json()
    turn, = result['turns']
    assert turn['status'] == 'COMPLETE' and turn['answer'] == 'chat-fork', turn
    assert turn['tools'][0]['request_key'] == 'agent-' + turn['id'] + '-0'
    assert turn['tools'][0]['receipt']['revision'] == context['revision']
    before = len(provider.calls)
    provider.mode = 'redirect'
    assert client.post(root + '/' + chat['id'] + '/turns', **args).json() == result
    assert create(client, base, ['read','fork'])[1]['id'] == chat['id']
    assert len(provider.calls) == before


def test_chat_membership_cannot_expose_another_users_history_or_a_restricted_previous_context(endpoint):
    client, base, provider = endpoint
    project = base.split('/')[4]
    app = client.app.state
    owner = app.auth.resolve_user('owner')['user_id']
    app.auth.create_user('guest', 'second-user-long-password', 'viewer')
    guest = app.auth.resolve_user('guest')['user_id']
    app.project_service.set_member(project, owner, guest, role='reader')
    root, original, context = create(client, base)
    login = client.post('/api/session/login', json={'username':'guest','password':'second-user-long-password'}).json()
    client.headers['x-csrf-token'] = login['csrf_token']
    assert client.get(root + '/' + original['id']).status_code == 404
    assert not client.get(root, params={'branch_id':'main'}).json()['chats']
    _, other, _ = create(client, base)
    assert other['id'] != original['id']
    app.project_service.set_member(project, owner, guest, role='reader', read_paths=['/items/visible'])
    assert client.get(root + '/' + other['id']).status_code == 403
    assert not client.get(root, params={'branch_id':'main'}).json()['chats']


def test_docs_only_chat_publishes_through_git_and_retains_the_same_receipt(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base, ['read', 'docs.edit'])
    provider.mode = 'article'
    body = {'version': chat['version'], 'prompt': 'Сохрани статью о проверке контракта.', 'context': context}
    url = root + '/' + chat['id'] + '/turns'
    sent = client.post(url, json=body, headers={'idempotency-key': 'write-note'})
    assert sent.status_code == 200, sent.text
    turn, = sent.json()['turns']
    assert turn['status'] == 'COMPLETE', turn
    step, = turn['tools']
    assert step['tool'] == 'save_project_article' and step['request_key'] == 'agent-' + turn['id'] + '-0'
    receipt = step['receipt']
    assert receipt['status'] == 'SAVED' and receipt['sync_status'] == 'PENDING'
    article = client.get(base.split('/agents')[0] + '/docs/notebook.md').json()
    assert article['commit'] == receipt['commit'] and article['subject']['id'] == 'inspect'
    offered = {tool['function']['name']: tool['function'] for key, _, call in provider.calls if key == '/api/chat' for tool in call['tools']}
    assert 'propose_patch' not in offered and 'submit_run' not in offered and 'fork_project' not in offered
    assert 'request_key' not in offered['save_project_article']['parameters']['properties']
    assert client.post(url, json=body, headers={'idempotency-key': 'write-note'}).json() == sent.json()
    assert client.get(base.split('/agents')[0] + '/doc-history?path=notebook.md').json()['versions'][0]['commit'] == receipt['commit']


def test_chat_pins_the_selected_tools_and_text_only_issues_no_mcp_grant(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base, ['read', 'docs.edit'], tool_names=['read_document'])
    assert chat['settings']['tool_names'] == ['read_document']
    question = {'version': chat['version'], 'prompt': 'Прочти справку', 'context': context}
    def ask(active, key):
        return client.post(root + '/' + active['id'] + '/turns', json=question,
                           headers={'idempotency-key': key}).json()['turns'][-1]
    assert ask(chat, 'read')['status'] == 'COMPLETE'
    advertised = [f['function']['name'] for path, _, body in provider.calls if path == '/api/chat' for f in body.get('tools', [])]
    assert set(advertised) == {'read_document'}
    grants = client.get('/api/v1/tokens').json()
    assert len(grants) == 1 and grants[0]['scopes'] == ['read'] and grants[0]['revoked']
    provider.mode = 'plain_text'
    _, text, _ = create(client, base, key='consult', tool_names=[])
    provider.calls.clear()
    answer = ask(text, 'consultation')
    assert answer['status'] == 'COMPLETE' and answer['answer'] == 'Текстовый ответ'
    assert not answer['tools'] and 'credential_id' not in answer
    assert all('tools' not in body for path, _, body in provider.calls if path == '/api/chat')
    assert client.get('/api/v1/tokens').json() == grants
    settings = {'profile':'lab', 'model':'test:small', 'digest':'b'*64, 'branch_id':'main','scopes':['read']}
    for names in [['save_project_article'], ['read_document','read_document'], 'read_document']:
        denied = client.post(root, json=settings | {'tool_names': names}, headers={'idempotency-key':'bad-set'})
        assert denied.json()['code'] == '0031_AGENT_TOOLS_INVALID'
    mismatch = client.post(root, json=settings | {'tool_names':['read_document']},headers={'idempotency-key':'consult'})
    assert mismatch.json()['code'] == '0491_IDEMPOTENCY_CONFLICT'


def test_unselected_tool_cannot_be_dispatched_even_within_the_granted_scope(endpoint):
    client, base, provider = endpoint
    root, chat, context = create(client, base, ['read', 'docs.edit'], tool_names=['article_history'])
    provider.mode = 'article'
    reply = client.post(root + '/' + chat['id'] + '/turns', json={'version':1,'prompt':'История','context':context},
                        headers={'idempotency-key':'history'}).json()['turns'][0]
    assert reply['status'] == 'FAILED' and reply['error'] == '0783_OLLAMA_TOOL_INVALID'
    assert not reply['tools']
    assert not client.get(base.split('/agents')[0] + '/docs').json()['pages']


@pytest.mark.parametrize('reply,code', [
    (429, '0021_AGENT_PROVIDER_HTTP'),
    ({'input_tokens': 5000}, '0016_AGENT_CONTEXT_LIMIT'),
    ({'model': 'different'}, '0019_AGENT_MODEL_CHANGED'),
    ({'model': 'demo', 'status': 'incomplete'}, '0022_AGENT_PROVIDER_INCOMPLETE'),
    ({'model': 'demo'}, '0024_AGENT_PROVIDER_PROTOCOL'),
])
def test_cloud_refusal_reaches_chat_without_losing_its_code(reply, code):
    from aps_app.adapters.agents.cloud import CloudProfile, Responses
    from planner.errors import PlannerError

    def serve(request):
        if isinstance(reply, int):
            return httpx.Response(reply)
        if request.url.path.endswith('/input_tokens') and 'input_tokens' not in reply:
            return httpx.Response(200, json={'input_tokens': 10})
        return httpx.Response(200, json=reply)

    async def send():
        async with httpx.AsyncClient(base_url='https://example.invalid/', transport=httpx.MockTransport(serve)) as client:
            model = Responses(CloudProfile('openai', ('demo',)), client)
            await model.chat('demo', [{'role': 'user', 'content': 'sample'}])

    with pytest.raises(PlannerError) as failure:
        asyncio.run(send())
    assert failure.value.code == code
