"""Loopback HTTP protocol fixture; it does not run a language model."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace


@contextmanager
def ollama_fixture():
    state = SimpleNamespace(mode='tools', calls=[])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            state.calls.append((self.path, dict(self.headers), None))
            if state.mode == 'redirect':
                self.send_response(302)
                self.send_header('Location', '/unexpected')
                self.end_headers()
            elif self.path == '/api/version':
                self.reply({'version': 'protocol-fixture'})
            elif self.path == '/api/tags':
                self.reply({'models': [{'model': 'test:small', 'digest': 'b' * 64, 'details': {'quantization_level': 'fixture'}},
                    {'model': 'test:cloud', 'digest': 'a' * 64}, {'model': 'not-listed'}]})
            else:
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state.calls.append((self.path, dict(self.headers), body))
            if self.path == '/api/show':
                self.reply({'capabilities': ['completion'] if state.mode == 'text' else ['completion', 'tools'],
                            **({'remote_host': 'cloud.invalid'} if state.mode == 'cloud' else {})})
            elif self.path == '/api/chat':
                if getattr(state, 'wait', None):
                    entered, resume = state.wait
                    entered.set()
                    resume.wait(8)
                messages = body['messages']
                result = {'role': 'assistant', 'content': ''}
                if messages[-1]['role'] == 'tool':
                    data = json.loads(messages[-1]['content'])
                    result['content'] = (data.get('sha256') or data.get('branch_id') or 'tool result') if state.mode != 'ignore_result' else 'No answer'
                elif state.mode == 'plain_text':
                    result['content'] = 'Текстовый ответ'
                elif state.mode == 'article':
                    result['tool_calls'] = [{'function': {'name': 'save_project_article', 'arguments': {
                        'path': 'notebook.md', 'base_commit': None, 'markdown': 'Заметка из диалога\n', 'subject': 'inspect'}}}]
                elif state.mode == 'fork':
                    revision = json.loads(messages[-1]['content'])['context']['revision']
                    result['tool_calls'] = [{'function': {'name': 'fork_project', 'arguments': {
                        'revision': revision, 'branch_id': 'chat-fork'}}}]
                elif state.mode == 'write':
                    result['tool_calls'] = [{'function': {'name': 'propose_patch', 'arguments': {}}}]
                elif state.mode != 'no_call':
                    result['tool_calls'] = [{'function': {'name': 'read_document', 'arguments': {
                        'identifier': 'docs/planner/TUTORIALS.md', 'revision': None, 'limit': -1 if state.mode == 'bad_args' else 1}}}]
                self.reply({'model': body['model'], 'message': result, 'done': True, 'eval_count': 12})
            else:
                self.send_error(404)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        state.origin = 'http://127.0.0.1:' + str(server.server_port)
        yield state
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


if __name__ == '__main__':
    import signal
    import sys
    from pathlib import Path

    with ollama_fixture() as fixture:
        output = Path(sys.argv[1])
        temp = output.with_suffix('.tmp')
        temp.write_text(json.dumps({'profiles': [{'id': 'lab', 'label': 'Проверочный сервер',
            'origin': fixture.origin, 'models': ['test:small']}]}))
        temp.replace(output)
        signal.pause()
