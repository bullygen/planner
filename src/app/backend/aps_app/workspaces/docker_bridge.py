"""Private handoff from APS to the operator's Docker CLI. No daemon socket in APS."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

from aps_app.launcher.entrypoint import GATE
from aps_app.workspaces.provision import WorkspaceProvisioner, private_directory
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, atomic_write

EDITOR_UID = 10001
ID = re.compile(r'[0-9a-f]{32}')
DIGEST = re.compile(r'[0-9a-f]{64}')


class DockerRequests:
    """One idempotent Docker operation per nonce. Only the host supplies acknowledgements."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def submit(self, action, workspace, generation):
        if (action not in ('start', 'stop', 'inspect') or not ID.fullmatch(workspace)
                or type(generation) is not int or not 1 <= generation < 2**63):
            raise ValueError('Некорректная заявка IDE')
        nonce = uuid.uuid4().hex
        message = self.directory / (nonce + '.request')
        answer = self.directory / (nonce + '.reply')
        atomic_json(message, {'id': nonce, 'action': action, 'workspace': workspace,
                              'generation': generation, 'expires': time.time() + 40})
        try:
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                if answer.exists():
                    reply = json.loads(answer.read_bytes())
                    if reply['state'] == 'error':
                        raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Исполнитель Docker не подтвердил операцию IDE. Проверьте журнал службы на хосте.')
                    return reply
                time.sleep(.1)
            raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Хост Docker не ответил на запрос IDE за 40 с')
        finally:
            message.unlink(missing_ok=True)
            answer.unlink(missing_ok=True)

    def next(self):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            for path in sorted(self.directory.glob('*.request')):
                try:
                    record = json.loads(path.read_bytes())
                    if record.pop('expires') < time.time():
                        path.unlink(missing_ok=True)
                    elif not path.with_suffix('.reply').exists():
                        return record
                except FileNotFoundError:
                    pass
            time.sleep(.15)
        return None

    def reply(self, nonce, answer):
        if not ID.fullmatch(nonce) or not isinstance(answer, dict):
            raise ValueError('Некорректный ответ Docker')
        state = answer.get('state')
        if state == 'running':
            valid = (set(answer) == {'state', 'container_id', 'image'}
                     and all(DIGEST.fullmatch(str(answer[key])) for key in ('container_id', 'image')))
        else:
            valid = state in ('stopped', 'error') and set(answer) == {'state'}
        if not valid:
            raise ValueError('Неподтверждённое состояние Docker')
        if (self.directory / (nonce + '.request')).exists():
            atomic_json(self.directory / (nonce + '.reply'), answer)


class DockerProvisioner(WorkspaceProvisioner):
    def __init__(self, registry):
        self.registry = registry
        self.base = registry.root.parent
        self.requests = DockerRequests(self.base / 'control')
        self.max_running = 3

    def _stage(self, service, project, actor, workspace, generation):
        # The editor only mounts its own leaves. Archive and gate are read-only.
        base = self.base
        for parent, path, editor_owns in (
            ('files', Path(workspace), True), ('inputs', Path(workspace) / str(generation), False),
            ('sockets', Path(workspace) / str(generation), True),
            ('bootstrap', Path(workspace) / str(generation), True),
        ):
            root = base / parent
            private_directory(root, root / path.parent)
            leaf = root / path
            leaf.mkdir(mode=0o700, exist_ok=True)
            if leaf.is_symlink() or not leaf.is_dir():
                raise PlannerError('WORKSPACE_RUNTIME_UNSAFE', 'Некорректный каталог IDE')
            if editor_owns:
                os.chown(leaf, EDITOR_UID, EDITOR_UID)
            else:
                leaf.chmod(0o755)
        archive = base / 'inputs' / workspace / str(generation) / 'workspace.zip'
        atomic_write(archive, service.export(project, actor, workspace))
        archive.chmod(0o444)
        return {'job_id': workspace, 'generation': generation, 'limits': {'wall_time_s': 28800}}

    def _request(self, binding, action):
        workspace, generation = binding['job_id'], binding['generation']
        reply = self.requests.submit(action, workspace, generation)
        if reply['state'] == 'stopped':
            return {'phase': 'STOPPED', 'stop_proof': True}
        if action == 'start':
            gate = self.base / 'inputs' / workspace / str(generation) / GATE
            atomic_json(gate, {'format_id': 'aps-launch-gate-1.0', 'identity': f'{workspace}:{generation}'})
            gate.chmod(0o444)
        return {'phase': 'RUNNING', **reply}

    def attestation(self, receipt, binding):
        if receipt['phase'] != 'RUNNING':
            raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Хост не подтвердил контейнер IDE')
        return {'kind': 'docker', 'container_id': receipt['container_id'], 'environment_digest': receipt['image']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('configure')
    setup.add_argument('--port', type=int, default=8080)
    commands.add_parser('next')
    commands.add_parser('reply').add_argument('id')
    args = parser.parse_args()
    base = Path(os.environ.get('APS_CONTAINER_STATE', '/opt/aps/build/container')).resolve() / 'ide-docker'
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.command == 'configure':
        if not 1 <= args.port <= 65535:
            parser.error('Недопустимый порт')
        parent = f'http://aps.localhost:{args.port}'
        atomic_json(base / 'gateway.json', {
            'docker_host': True, 'root': str(base / 'routes'), 'socket_root': str(base / 'sockets'),
            'bootstrap_root': str(base / 'bootstrap'), 'parent_origin': parent,
            'origin_template': f'http://{{workspace_id}}.aps.localhost:{args.port}',
            'api_origin': 'http://aps.localhost:8080'})
    else:
        requests = DockerRequests(base / 'control')
        if args.command == 'next':
            print(json.dumps(requests.next()))
        else:
            requests.reply(args.id, json.loads(sys.stdin.buffer.read(2048)))


if __name__ == '__main__':
    main()
