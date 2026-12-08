"""Check a real CPU Ollama OCI rootfs and a preverified model under local_check.

Run as a mapped user inside a private network namespace with only loopback.
No host daemon, registry access or model download occurs during the check.
"""

import argparse
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


def latency(origin, model, *, tools=()):
    # The structured call can be delivered as one event at the end. Only a
    # nonempty content event gives a measured time to the first visible text.
    question = ('Use read_document for docs/planner/TUTORIALS.md, source reference, offset 0, limit 1. '
                'Then give the SHA-256 returned by that tool.' if tools else
                'What is 2 + 2? Reply with just one digit.')
    payload = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': question}], 'stream': True,
        'options': {'num_ctx': 4096, 'num_predict': 256, 'temperature': 0, 'num_thread': 1, 'num_batch': 32},
        **({'tools': tools} if tools else {})}).encode()
    runs = []
    for state in ('cold', 'warm_same_prompt'):
        started = time.perf_counter()
        first_visible = first_event = None
        content, calls = [], []
        with urlopen(Request(origin + '/api/chat', data=payload, headers={'Content-Type': 'application/json'}), timeout=40) as stream:
            for line in stream:
                chunk = json.loads(line)
                now = time.perf_counter() - started
                message = chunk.get('message', {})
                if message.get('content'):
                    if first_visible is None: first_visible = now
                    content.append(message['content'])
                if message.get('tool_calls'): calls.extend(message['tool_calls'])
                if first_event is None and (message.get('content') or message.get('tool_calls')): first_event = now
                if chunk.get('done'): break
            else: raise RuntimeError('Ollama closed the stream without a completion')
        observed = {key: chunk.get(key) for key in ('total_duration','load_duration','prompt_eval_count','prompt_eval_duration','eval_count','eval_duration')}
        duration = observed['eval_duration']
        runs.append({'state': state, 'elapsed_s': time.perf_counter()-started, 'first_visible_text_s': first_visible,
            'first_content_or_tool_s': first_event, 'counters': observed, 'tokens_per_second':
            observed['eval_count']/(duration/1e9) if duration and observed['eval_count'] is not None else None,
            'text': ''.join(content)[:1200], 'calls': calls})
    return runs


def browser_question(output, model, action):
    node = Path('build/tools/node-v26.13.1-linux-x64/bin/node').resolve()
    # Keep Uvicorn alive independently of Playwright. Releasing the browser
    # and its driver frees their PID and RAM budgets while the same question runs.
    with (output / 'live-api.log').open('w') as log:
        server = subprocess.Popen([sys.executable, '-I', 'tests/app/web/server.py', '--no-worker',
                                   '--output', str(output)], stdout=log, stderr=log)
    try:
        subprocess.run([str(node), 'tests/app/web/ollama-live.mjs', sys.executable, str(output), model, action], check=True)
        submitted = json.loads((output / 'browser-submitted.json').read_text())
        database = (output / 'data/system/jobs.sqlite').resolve().as_uri() + '?mode=ro'
        deadline = time.monotonic() + 46
        with sqlite3.connect(database, uri=True) as db:
            while True:
                if server.poll() is not None:
                    raise RuntimeError('Private API stopped before the answer')
                data, settings = db.execute('SELECT turns,settings FROM agent_chats WHERE project_id=? AND id=?',
                    (submitted['project_id'], submitted['chat_id'])).fetchone()
                turn = next(row for row in json.loads(data) if row['id'] == submitted['turn_id'])
                if turn['status'] != 'RUNNING' or time.monotonic() >= deadline:
                    break
                time.sleep(.25)
        info = json.loads(settings)
        result = submitted | {'turn': turn, 'model': info['model'], 'profile': info['profile'],
                              'model_is_real': True, 'browser_disconnected': True}
        (output / 'chat-answered.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        document = next((tool.get('receipt', {}).get('sha256') for tool in turn['tools']
                         if tool['tool'] == 'read_document' and tool['status'] == 'RETURNED'), None)
        if document:
            result['answer_matches_tool_document'] = document in (turn['answer'] or '')
            (output / 'chat-answered.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        if action == 'article':
            written = [call for call in turn['tools'] if call['tool'] == 'save_project_article'
                       and call['status'] == 'RETURNED' and call.get('receipt', {}).get('status') == 'SAVED']
            if len(written) != 1:
                raise RuntimeError('Expected one real MCP article save: ' + str(turn['tools']))
            commit = written[0]['receipt']['commit']
            book = output/'data/services/docs'/(submitted['project_id'] + '.git')
            actual = subprocess.check_output(['git','--git-dir='+str(book),'show',commit+':articles/antenna.md'],text=True)
            result['article'] = {'commit': commit, 'markdown': actual, 'sync_status': written[0]['receipt']['sync_status'],
                                 'body_matches_request': actual.strip() == 'Integration time is measured in seconds.'}
            (output/'chat-answered.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
            if not result['article']['body_matches_request']:
                raise RuntimeError('Stored article differs from the requested text')
        if turn['status'] != 'COMPLETE' or not turn['answer']:
            raise RuntimeError('Persisted question status: ' + turn['status'] + ' / ' + str(turn['error']))
        return result
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=2)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rootfs', required=True, type=Path)
    parser.add_argument('--models', required=True, type=Path)
    parser.add_argument('--model', required=True)
    parser.add_argument('--mmap', action='store_true', help='Request memory-mapped weights in the approved CPU profile')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--mode', choices=('check', 'chat', 'latency-text', 'latency-tool', 'browser-chat', 'browser-read', 'browser-article'), default='check')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    group = Path('/proc/self/cgroup').read_text().strip()
    assert group.startswith('0::/') and 'aps-local-check-' in group
    assert os.getuid() == 0 and int(Path('/proc/self/uid_map').read_text().split()[1]) != 0
    subprocess.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    assert {name for _, name in socket.if_nameindex()} == {'lo'}
    routes = json.loads(subprocess.check_output(['ip', '-j', 'route', 'show']))
    assert not routes
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    cgroup = Path('/sys/fs/cgroup') / group[3:].lstrip('/')
    limits = {name: (cgroup / name).read_text().strip() for name in ('memory.max','memory.swap.max','cpu.max','pids.max')}
    assert int(limits['memory.max']) <= 1024**3 and limits['memory.swap.max']=='0' and int(limits['pids.max']) <= 128
    quota, period = map(int, limits['cpu.max'].split())
    assert quota <= period
    with tempfile.TemporaryDirectory(prefix='aps-live-ollama-') as temporary:
        temp = Path(temporary)
        bundle = temp / 'bundle'
        bundle.mkdir()
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        origin = 'http://127.0.0.1:' + str(port)
        subprocess.run(['runc', 'spec'], cwd=bundle, check=True)
        config = bundle / 'config.json'
        spec = json.loads(config.read_text())
        spec['root'] = {'path': str(args.rootfs.resolve()), 'readonly': True}
        # The guard owns this subtree. A runtime that selects a sibling never starts inference.
        command = 'cg=$(cat /proc/self/cgroup); case "$cg" in "$APS_EXPECTED_GROUP"|"$APS_EXPECTED_GROUP"/*) exec /usr/bin/ollama serve;; *) exit 77;; esac'
        spec['process'].update(terminal=False, cwd='/tmp', user={'uid':65534,'gid':65534}, args=['/bin/sh','-ec',command],
            env=['PATH=/usr/bin:/bin','HOME=/tmp','TMPDIR=/tmp','OLLAMA_MODELS=/models','OLLAMA_NO_CLOUD=1',
                 'OLLAMA_HOST='+origin.removeprefix('http://'),'OLLAMA_NUM_PARALLEL=1','OLLAMA_MAX_LOADED_MODELS=1',
                 'OLLAMA_KEEP_ALIVE=20s','GOMAXPROCS=1','OMP_NUM_THREADS=1','OPENBLAS_NUM_THREADS=1',
                 'APS_EXPECTED_GROUP='+group], noNewPrivileges=True)
        spec['process']['capabilities'] = {key: [] for key in spec['process']['capabilities']}
        spec['linux']['namespaces'] = [n for n in spec['linux']['namespaces'] if n['type'] not in ('network','cgroup')]
        spec['linux']['cgroupsPath'] = group[3:] + '/ollama-provider'
        spec['mounts'] += [{'destination':'/models','type':'bind','source':str(args.models.resolve()),'options':['rbind','ro','noexec','nosuid','nodev']},
            {'destination':'/tmp','type':'tmpfs','source':'tmpfs','options':['nosuid','nodev','mode=1777','size=64m']}]
        config.write_text(json.dumps(spec))
        (output/'oci-config.json').write_text(json.dumps(spec,indent=2))
        runtime = ['runc','--root',str(temp/'state')]
        identifier = 'aps-ollama'
        with (output / 'ollama.log').open('w') as log:
            process = subprocess.Popen([*runtime,'run','--bundle',str(bundle),'--pid-file',str(temp/'pid'),identifier],
                                       stdout=log, stderr=log)
        receipt = {'guard':group,'limits':limits,'external_routes':routes,'interfaces':['lo'],
                   'model':args.model,'mode':args.mode,'live_inference':False,'target_server':False}
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(f'OCI runtime exited with {process.returncode}')
                try:
                    with urlopen(origin+'/api/version',timeout=.25) as response:
                        receipt['version']=json.load(response)['version']; break
                except (URLError, TimeoutError): time.sleep(.05)
            else: raise RuntimeError('Ollama did not become ready')
            init_pid=int((temp/'pid').read_text())
            receipt['provider_cgroup']=Path('/proc',str(init_pid),'cgroup').read_text().strip()
            assert receipt['provider_cgroup'].startswith(group+'/')
            profile=temp/'profiles.json'
            profile.write_text(json.dumps({'profiles':[{'id':'local-test','origin':origin,'models':[args.model],'inference':{'num_thread':1,'num_batch':32, **({'use_mmap': True} if args.mmap else {})}}]}))
            os.environ['APS_OLLAMA_PROFILES']=str(profile)
            if args.mode.startswith('browser-'):
                saved = browser_question(output, args.model, args.mode.removeprefix('browser-'))
                receipt.update(status=saved['turn']['status'], live_inference=bool(saved['turn']['usage']), chat_id=saved['chat_id'])
                return
            from aps_app.adapters.web.api import create_app
            from fastapi.testclient import TestClient
            app=create_app(output/'data',allow_insecure_lan=True,allowed_hosts=['testserver'])
            app.state.auth.create_user('owner','local-model-fixture-password','admin',bootstrap=True)
            with TestClient(app) as api:
                login=api.post('/api/session/login',json={'username':'owner','password':'local-model-fixture-password'}).json()
                api.headers['x-csrf-token']=login['csrf_token']
                project=api.post('/api/v1/projects',json={'title':'Offline Ollama check'}).json()
                root='/api/v1/projects/'+project['project_id']+'/agents'
                models=api.get(root+'/ollama/local-test/models');models.raise_for_status()
                selected,=models.json()['models']
                assert selected['name']==args.model
                identity={'model':args.model,'digest':selected['digest']}
                receipt['inventory']=models.json()
                start=time.monotonic()
                if args.mode.startswith('latency-'):
                    tools = []
                    if args.mode == 'latency-tool':
                        grant = api.post('/api/v1/tokens', json={'project_id': project['project_id'], 'scopes': ['read'],
                            'audience': 'aps-mcp-v1'}).json()
                        try:
                            listed = api.post('/mcp/', headers={'Authorization': 'Bearer ' + grant['token'], 'Cookie': '',
                                'Accept':'application/json, text/event-stream'}, json={'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}})
                            listed.raise_for_status()
                            descriptor = next(t for t in listed.json()['result']['tools'] if t['name'] == 'read_document')
                            tools = [{'type':'function','function':{'name':descriptor['name'],'description':descriptor['description'],
                                                                      'parameters':descriptor['inputSchema']}}]
                        finally: api.delete('/api/v1/tokens/'+grant['id'])
                    receipt['timings'] = latency(origin, args.model, tools=tools)
                    receipt.update(status='MEASURED', live_inference=True)
                    print(json.dumps(receipt['timings'],ensure_ascii=False))
                    return
                if args.mode=='check':
                    answer=api.post(root+'/ollama/local-test/check',json=identity)
                else:
                    chat=api.post(root+'/chats',json=identity|{'profile':'local-test','scopes':['read'],'branch_id':'main'},
                                  headers={'idempotency-key':'new'});chat.raise_for_status()
                    session=chat.json()
                    answer=api.post(root+'/chats/'+session['id']+'/turns',headers={'idempotency-key':'question'},json={
                        'version':session['version'],'prompt':'What is 2 + 2? Answer only with the numeric result. No tools are needed.',
                        'context':{'project_id':project['project_id'],'branch_id':'main','revision':project['revision'],'space':'code'}})
                receipt.update(elapsed_s=time.monotonic()-start,http_status=answer.status_code,response=answer.json())
                if args.mode=='check':
                    receipt['status']=answer.json().get('status',answer.json().get('code','FAILED'))
                    receipt['live_inference']=True if answer.json().get('calls') or receipt['status'] in {'0783_OLLAMA_TOOL_INVALID','0784_OLLAMA_TOOL_RESULT_UNUSED'} else None
                else:
                    turn=answer.json()['turns'][0]
                    receipt['status']=turn['status'];receipt['live_inference']=bool(turn['usage'])
                    reopened=api.get(root+'/chats/'+session['id']);reopened.raise_for_status()
                    receipt['persisted_answer_equal']=reopened.json()['turns']==answer.json()['turns']
                    assert receipt['persisted_answer_equal']
                print(json.dumps({key:receipt[key] for key in ('version','status','http_status','elapsed_s')},ensure_ascii=False))
        finally:
            if process.poll() is None:
                subprocess.run([*runtime,'kill',identifier,'TERM'],capture_output=True)
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    subprocess.run([*runtime,'kill',identifier,'KILL'],capture_output=True)
                    process.wait(timeout=2)
            receipt['runtime_exit']=process.returncode
            receipt['memory_events']=(cgroup/'memory.events').read_text().splitlines()
            receipt['memory_pressure']=(cgroup/'memory.pressure').read_text().splitlines()
            receipt['io_pressure']=(cgroup/'io.pressure').read_text().splitlines()
            (output/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
        expected = 'VERIFIED_TOOL_ROUNDTRIP' if args.mode == 'check' else 'COMPLETE'
        if receipt['status'] != expected:
            raise SystemExit(3)


if __name__=='__main__':
    main()
