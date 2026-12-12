"""Operator-owned launch policy for code-server over the existing signed launcher."""
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import stat
from zipfile import ZipFile

from aps_app.launcher.entrypoint import GATE
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.protocol import attempt_identity
from aps_app.workspaces.source.git import MAX_FILES, MAX_TREE
from planner.errors import PlannerError
from planner.storage.local_project_store import safe_path


class WorkspacePolicy(LaunchPolicy):
    def __init__(self, value):
        fields = {'format_id', 'volumes_root', 'images', 'profiles', 'socket_root', 'bootstrap_root',
                  'network', 'idle_timeout_s'}
        if (not isinstance(value, dict) or not fields <= value.keys() or value.keys() - fields - {'ca_file'}
                or value['format_id'] != 'aps-workspace-launch-policy-1.0'):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Нужна политика запуска IDE')
        super().__init__({'format_id': 'aps-launch-policy-1.0',
                          **{key: value[key] for key in ('volumes_root', 'images', 'profiles')}})
        self.network = value['network']
        self.idle = value['idle_timeout_s']
        if (not isinstance(self.network, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}', self.network)
                or self.network in {'host', 'none', 'bridge', 'private', 'pasta', 'slirp4netns'}
                or type(self.idle) is not int or self.idle <= 0):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Задайте отдельную внутреннюю сеть IDE и положительный idle timeout')
        self.sockets = self._mount_path(value['socket_root'])
        self.bootstrap = self._mount_path(value['bootstrap_root'])
        roots = (self.root, self.sockets, self.bootstrap)
        if any(a.is_relative_to(b) for i, a in enumerate(roots) for j, b in enumerate(roots) if i != j):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Для файлов, сокетов и подключения IDE нужны отдельные каталоги')
        self.ca = None
        if value.get('ca_file'):
            with self._mount_path(value['ca_file']).open('rb') as stream:
                pem = stream.read(1024 * 1024 + 1)
            certificate = rb'-----BEGIN CERTIFICATE-----[\r\n]+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----'
            if len(pem) > 1024 * 1024 or not re.fullmatch(rb'\s*(?:' + certificate + rb'\s*)+', pem):
                raise PlannerError('LAUNCH_POLICY_INVALID', 'Для IDE нужен PEM только с публичными сертификатами CA')
            ssl.create_default_context(cadata=pem.decode('ascii'))
            self.ca = pem

    @staticmethod
    def _mount_path(value):
        path = Path(value)
        if not path.is_absolute() or path == Path('/') or any(c in str(path) for c in (':', ',', '\n', '\0')):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Нужен абсолютный путь тома IDE')
        return path.resolve()

    def paths(self, workspace, generation):
        return {'input': self._volume(workspace, generation, 'input'),
                'workspace': safe_path(self.root, f'{workspace}/editor'),
                'socket': safe_path(self.sockets, f'{workspace}/{generation}'),
                'bootstrap': safe_path(self.bootstrap, f'{workspace}/{generation}')}

    def plan(self, payload, *, uid=None, gid=None):
        image, name, argv = self._container(payload, uid, gid, prefix='aps-ide', network=self.network)
        identity = attempt_identity(payload)
        paths = self.paths(payload['job_id'], payload['generation'])
        for role, destination, access in (('input', '/input', 'ro'), ('workspace', '/workspace', 'rw'),
                ('socket', '/run/aps-ide', 'rw'), ('bootstrap', '/run/aps-connection', 'ro')):
            argv.extend(['--volume', f'{paths[role]}:{destination}:{access},z'])
        argv.extend(['--workdir=/workspace', '--entrypoint=/opt/venv/bin/python', '--label', f'aps.launch_identity={identity}',
                     '--label', 'aps.workspace_network=' + self.network,
                     '--env', 'HOME=/workspace/home', '--env', 'PATH=/opt/venv/bin:/usr/bin:/bin',
                     '--env', 'APS_WORKSPACE_CONNECTION_FILE=/run/aps-connection/connection.json',
                     '--env', 'MISSION_PLANNER_SOAP_ROOT=/opt/aps/external/spacecraft/soap_runtime',
                     '--env', 'CUDA_VISIBLE_DEVICES='])
        if self.ca:
            argv.extend(['--env', 'APS_API_CA_FILE=/input/ca.pem', '--env', 'NODE_EXTRA_CA_CERTS=/input/ca.pem'])
        argv.extend([image, '-I', '-B', '-m', 'aps_app.workspaces.entrypoint', '--identity', identity,
                     '--timeout', str(payload['limits']['wall_time_s']), '--idle', str(self.idle)])
        return {'format_id': 'aps-workspace-launch-plan-1.0', 'name': name, 'identity': identity, 'image': image,
                'argv': argv, 'volume_paths': {role: str(path) for role, path in paths.items()},
                'limits': dict(payload['limits']), 'network': self.network,
                'ca_sha256': hashlib.sha256(self.ca).hexdigest() if self.ca else None}


class WorkspaceDriver(PodmanDriver):
    def stop(self, container):
        self._run(['stop', '--time', '10', container])
        self._run(['wait', container])

    def prepare(self, plan, payload):
        self.check_host()
        paths = {key: Path(value) for key, value in plan['volume_paths'].items()}
        self.check_directories(paths.values())
        _, description = self._run(['network', 'inspect', plan['network']])
        networks = json.loads(description)
        if (len(networks) != 1 or networks[0].get('name') != plan['network']
                or networks[0].get('internal') is not True or networks[0].get('driver') != 'bridge'):
            raise PlannerError('LAUNCH_NETWORK_UNSAFE', 'Для IDE нужна внутренняя сеть bridge')
        if os.path.lexists(paths['input'] / GATE):
            raise PlannerError('LAUNCH_WORKSPACE_USED', 'Новая IDE требует закрытый gate')
        if plan['ca_sha256']:
            ca = paths['input'] / 'ca.pem'
            if ca.is_symlink() or not ca.is_file() or ca.stat().st_size > 1024 * 1024 or hashlib.sha256(ca.read_bytes()).hexdigest() != plan['ca_sha256']:
                raise PlannerError('LAUNCH_INPUT_CHANGED', 'Сертификаты IDE расходятся с политикой launcher')
        fd = os.open(paths['input'] / 'workspace.zip', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_TREE + 1024 * 1024
                    or hashlib.file_digest(stream, 'sha256').hexdigest() != payload['request_sha256']):
                raise PlannerError('LAUNCH_INPUT_CHANGED', 'Архив рабочей области отличается от подписанного запроса')
            with ZipFile(stream) as archive:
                marker = archive.getinfo('.aps/workspace.json')
                if len(archive.infolist()) > MAX_FILES + 1 or marker.file_size > 8192:
                    raise PlannerError('LAUNCH_INPUT_CHANGED', 'Некорректный состав архива IDE')
                if json.loads(archive.read(marker)).get('id') != payload['job_id']:
                    raise PlannerError('LAUNCH_INPUT_CHANGED', 'Архив принадлежит другой рабочей области')
        self.check_image(plan['image'])
