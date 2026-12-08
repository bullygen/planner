"""Request an isolated IDE from the trusted launcher after workspace authorization."""
import fcntl
import hashlib
import json
import os
import re
import stat
import time
import uuid
from pathlib import Path

from aps_app.launcher.protocol import load_key, sign_request, verify_response
from aps_app.launcher.socket_transport import SocketLauncher
from aps_app.workspaces.launch import WorkspacePolicy
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, atomic_write


def private_directory(root, path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    current = root
    for part in ('', *path.relative_to(root).parts):
        current = current / part
        current.mkdir(mode=0o700, exist_ok=True)
        info = current.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PlannerError('WORKSPACE_RUNTIME_UNSAFE', 'Для запуска IDE нужен приватный каталог службы')


class WorkspaceProvisioner:
    def __init__(self, registry, launcher, profile, environment, max_running):
        self.registry, self.launcher = registry, launcher
        self.profile, self.environment = profile, environment
        self.max_running = max_running
        policy = launcher.policy
        if (policy.sockets != registry.socket_root or policy.bootstrap != registry.bootstrap_root
                or profile not in policy.profiles or environment not in policy.images or registry.trusted_fixture
                or type(max_running) is not int or max_running <= 0):
            raise PlannerError('WORKSPACE_RUNTIME_CONFIG', 'Данные gateway и политики launcher IDE должны совпадать')

    @classmethod
    def from_file(cls, registry, filename):
        values = json.loads(Path(filename).read_bytes())
        if not isinstance(values, dict) or set(values) != {'policy', 'key_file', 'socket', 'profile_id', 'environment_digest', 'max_running'}:
            raise PlannerError('WORKSPACE_RUNTIME_CONFIG', 'Нужна конфигурация подключения к launcher IDE')
        policy = WorkspacePolicy(json.loads(Path(values['policy']).read_bytes()))
        launcher = SocketLauncher(policy, load_key(values['key_file']), values['socket'])
        return cls(registry, launcher, values['profile_id'], values['environment_digest'], values['max_running'])

    def _request(self, binding, action):
        now = time.time()
        request = {**binding, 'action': action, 'issued_at': now, 'expires_at': now + 30, 'nonce': uuid.uuid4().hex}
        response = self.launcher.handle(sign_request(request, self.launcher.key))
        return verify_response(response, request, self.launcher.key)

    def _stage(self, service, project, actor, workspace, generation):
        policy = self.launcher.policy
        paths = policy.paths(workspace, generation)
        for key, root in [('input', policy.root), ('workspace', policy.root),
                          ('socket', policy.sockets), ('bootstrap', policy.bootstrap)]:
            private_directory(root, paths[key])
        archive = service.export(project, actor, workspace)
        atomic_write(paths['input'] / 'workspace.zip', archive)
        if policy.ca:
            atomic_write(paths['input'] / 'ca.pem', policy.ca)
        limits = {key: policy.profiles[self.profile][key] for key in ('cpu_count', 'rss_bytes', 'pids', 'wall_time_s')}
        return {'format_id': 'aps-launcher-request-1.0', 'job_id': workspace, 'generation': generation,
                'request_sha256': hashlib.sha256(archive).hexdigest(), 'profile_id': self.profile,
                'environment_digest': self.environment, 'limits': limits,
                'volumes': {role: f'{workspace}.{generation}.{role}' for role in ('input', 'workspace')}}

    def _occupied(self, directory, exclude=None):
        occupied = 0
        for path in directory.glob('*.json'):
            if path.stem == exclude:
                continue
            other = json.loads(path.read_bytes())
            if other.get('released'):
                continue
            try:
                receipt = self._request(other['binding'], 'inspect')
            except PlannerError:
                receipt = {}  # An unconfirmed stop still occupies the slot.
            if receipt.get('phase') == 'STOPPED' and receipt.get('stop_proof'):
                atomic_json(path, {**other, 'released': True})
                (self.registry.root / (path.stem + '.json')).unlink(missing_ok=True)
            else:
                occupied += 1
        return occupied

    def occupied(self):
        directory = self.registry.root / 'launches'
        private_directory(self.registry.root, directory)
        with (directory / 'admission.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._occupied(directory)

    def stop(self, service, project, actor, workspace, generation, *, revoke_tokens=None):
        service.read(project, actor, workspace)
        directory = self.registry.root / 'launches'
        private_directory(self.registry.root, directory)
        with (directory / 'admission.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = directory / (workspace + '.json')
            if not re.fullmatch('[a-f0-9]{32}', workspace) or not path.is_file():
                raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
            state = json.loads(path.read_bytes())
            if state['user'] != actor or state['project'] != project:
                raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
            if state['binding']['generation'] != generation:
                raise PlannerError('WORKSPACE_RUNTIME_CHANGED', 'Открыто другое поколение IDE')
            receipt = self._request(state['binding'], 'stop')
            if receipt['phase'] != 'STOPPED' or not receipt.get('stop_proof'):
                raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Остановка IDE не подтверждена')
            atomic_json(path, {**state, 'released': True})
            (self.registry.root / (workspace + '.json')).unlink(missing_ok=True)
            if revoke_tokens:
                revoke_tokens(actor, project, workspace)
            return {'state': 'STOPPED', 'generation': generation}

    def ensure(self, service, project, actor, workspace, expected_generation=None):
        if (not re.fullmatch('[a-f0-9]{32}', workspace) or not re.fullmatch('aps_[a-f0-9]{32}', project)
                or not re.fullmatch('u:[a-f0-9]{32}', actor)):
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
        service.read(project, actor, workspace)
        directory = self.registry.root / 'launches'
        private_directory(self.registry.root, directory)
        state_file = directory / (workspace + '.json')
        route_file = self.registry.root / (workspace + '.json')
        with (directory / 'admission.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = json.loads(state_file.read_bytes()) if state_file.exists() else None
            if expected_generation is not None and (not state or state.get('released')
                    or state['binding']['generation'] != expected_generation or state['expires'] <= time.time()):
                raise PlannerError('WORKSPACE_RUNTIME_CHANGED', 'Сеанс IDE завершился или сменил поколение')
            generation = 1
            if state:
                if state['project'] != project or state['user'] != actor:
                    raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
                binding = state['binding']
                expired = state['expires'] <= time.time()
                action = 'start'
                if expected_generation is not None:
                    action = 'inspect'
                elif expired:
                    action = 'stop'
                receipt = ({'phase': 'STOPPED', 'stop_proof': True} if state.get('released')
                           else self._request(binding, action))
                if receipt['phase'] == 'STOPPED' and receipt.get('stop_proof'):
                    generation = binding['generation'] + 1
                    route_file.unlink(missing_ok=True)
                    atomic_json(state_file, {**state, 'released': True})
                    if expected_generation is not None:
                        raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'IDE остановлена')
                    state = None
            if state is None:
                if self._occupied(directory, workspace) >= self.max_running:
                    raise PlannerError('WORKSPACE_CAPACITY', 'Свободные места для IDE закончились')
                binding = self._stage(service, project, actor, workspace, generation)
                state = {'project': project, 'user': actor, 'binding': binding,
                         'expires': time.time() + binding['limits']['wall_time_s']}
                # Persist the exact attempt before requesting a Podman effect.
                atomic_json(state_file, state)
                receipt = self._request(binding, 'start')
            if state['expires'] <= time.time():
                raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Истёк срок работы IDE')
            attestation = self.attestation(receipt, binding)
            atomic_json(route_file, {'format_id': 'aps-workspace-runtime-1.0', 'workspace_id': workspace,
                'project_id': project, 'user_id': actor, 'generation': binding['generation'], 'state': 'READY',
                'expires': state['expires'], 'attestation': attestation})
            return self.registry.resolve(workspace)

    def attestation(self, receipt, binding):
        proof = receipt.get('kernel') or {}
        if (receipt['phase'] != 'RUNNING' or not receipt['gate_opened'] or not proof.get('namespaces')
                or proof.get('method') != 'linux-cgroup-v2-proc'):
            raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Launcher ещё не подтвердил работающую IDE')
        return {'kind': 'rootless-podman', 'kernel_verified': True,
                'container_id': receipt['container_id'], 'environment_digest': binding['environment_digest']}
