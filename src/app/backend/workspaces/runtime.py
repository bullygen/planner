"""Routing records published by a trusted workspace controller, never by project code.

This registry describes a running endpoint, not proof that a container was
launched. Production publishers must supply the checked launcher receipt.
The gateway probes connectivity separately and rechecks the lease on use.
"""

import ipaddress
import json
import math
import os
import re
import stat
import time
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from aps_app.adapters.web.hosts import host_name
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json


def origin(value):
    if not isinstance(value, str) or len(value) > 512:
        raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Нужен origin сервиса IDE')
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Некорректный origin') from None
    host = parsed.hostname or ''
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == 'localhost' or host.endswith('.localhost')
    if (parsed.scheme not in {'http', 'https'} or parsed.scheme == 'http' and not loopback
            or not host or parsed.username or parsed.password or parsed.path not in {'', '/'}
            or parsed.query or parsed.fragment or port is not None and not 1 <= port <= 65535
            or not re.fullmatch(r'[A-Za-z0-9.\-:\[\]]+', host)):
        raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Нужен HTTPS origin без credentials; HTTP допустим только на loopback')
    try:
        name = host_name(host)
    except ValueError:
        raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Некорректный hostname IDE') from None
    suffix = '' if port is None or (parsed.scheme, port) in {('http', 80), ('https', 443)} else ':' + str(port)
    return parsed.scheme + '://' + name + suffix


@dataclass(frozen=True)
class WorkspaceEndpoint:
    project_id: str
    workspace_id: str
    user_id: str
    generation: int
    origin: str
    socket_path: Path
    folder: str
    expires: float
    isolation: str
    proof_identity: str

    def public(self):
        return {'state': 'READY', 'generation': self.generation, 'origin': self.origin,
                'url': self.origin + '/?' + urlencode({'folder': self.folder}),
                'expires': self.expires, 'isolation': self.isolation}


class WorkspaceRuntimeRegistry:
    def __init__(self, root, socket_root, *, parent_origin, origin_template, clock=time.time,
                 trusted_fixture=False, bootstrap_root=None, api_origin=None):
        self.root, self.socket_root = Path(root).absolute(), Path(socket_root).absolute()
        self.parent_origin = origin(parent_origin)
        if not isinstance(origin_template, str) or origin_template.count('{workspace_id}') != 1:
            raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Нужен отдельный origin с workspace_id для каждой IDE')
        probe = origin(origin_template.replace('{workspace_id}', 'a' * 32))
        if not urlsplit(probe).hostname.startswith('a' * 32 + '.') or probe == self.parent_origin:
            raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'ID workspace должен быть отдельной первой меткой hostname')
        self.origin_template = probe.replace('a' * 32 + '.', '{workspace_id}.', 1)
        self.clock, self.trusted_fixture = clock, trusted_fixture
        self.provisioner = None
        self.docker_host = False
        self.shared_listener = False
        self.editor_uid = os.geteuid()
        self.bootstrap_root = Path(bootstrap_root).absolute() if bootstrap_root is not None else None
        self.api_origin = origin(api_origin or parent_origin)

    @classmethod
    def from_file(cls, path):
        value = json.loads(Path(path).read_text())
        if not {'root', 'socket_root', 'parent_origin', 'origin_template'} <= set(value) or set(value) - {
                'root', 'socket_root', 'parent_origin', 'origin_template', 'bootstrap_root', 'api_origin',
                'launcher_config', 'docker_host', 'shared_listener'}:
            raise PlannerError('WORKSPACE_RUNTIME_CONFIG', 'Неизвестные поля конфигурации IDE gateway')
        config = value.pop('launcher_config', None)
        docker_host = value.pop('docker_host', False)
        shared = value.pop('shared_listener', False)
        if type(docker_host) is not bool or docker_host and config or type(shared) is not bool:
            raise PlannerError('WORKSPACE_RUNTIME_CONFIG', 'Выберите один исполнитель IDE')
        registry = cls(**value)
        if shared:
            parent = urlsplit(registry.parent_origin)
            if (not config or parent.scheme != 'http' or parent.hostname != 'aps.localhost'
                    or registry.origin_template != 'http://{workspace_id}.' + parent.netloc):
                raise PlannerError('WORKSPACE_RUNTIME_CONFIG', 'Для SSH нужны launcher и один порт APS и IDE на aps.localhost')
        registry.shared_listener = shared or docker_host
        if docker_host:
            from aps_app.workspaces.docker_bridge import DockerProvisioner, EDITOR_UID
            registry.docker_host = True
            registry.editor_uid = EDITOR_UID
            registry.provisioner = DockerProvisioner(registry)
        if config:
            from aps_app.workspaces.provision import WorkspaceProvisioner
            registry.provisioner = WorkspaceProvisioner.from_file(registry, config)
        return registry

    @property
    def csp_origin(self):
        return self.origin_template.replace('{workspace_id}', '*').rstrip('/')

    def resolve(self, workspace_id):
        if not isinstance(workspace_id, str) or not re.fullmatch('[a-f0-9]{32}', workspace_id):
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена')
        try:
            root_info = self.root.lstat()
            if not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.geteuid() or root_info.st_mode & 0o077:
                raise PlannerError('WORKSPACE_RUNTIME_UNSAFE', 'Каталог маршрутов IDE должен принадлежать службе')
            path = self.root / (workspace_id + '.json')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 16384:
                    raise PlannerError('WORKSPACE_RUNTIME_UNSAFE', 'Недопустимая запись маршрута IDE')
                value = json.loads(stream.read(16385))
        except FileNotFoundError:
            raise PlannerError('WORKSPACE_LAUNCHER_NOT_CONFIGURED', 'Исполнитель этой рабочей области ещё не запущен') from None
        except (OSError, ValueError):
            raise PlannerError('WORKSPACE_RUNTIME_UNSAFE', 'Маршрут IDE недоступен или повреждён') from None
        required = {'format_id', 'project_id', 'workspace_id', 'user_id', 'generation', 'expires', 'state', 'attestation'}
        if not required <= value.keys() or set(value) - required - {'folder'} or value['format_id'] != 'aps-workspace-runtime-1.0':
            raise PlannerError('WORKSPACE_RUNTIME_INVALID', 'Некорректный маршрут IDE')
        if (value['workspace_id'] != workspace_id or not isinstance(value['project_id'], str)
                or not re.fullmatch('aps_[a-f0-9]{32}', value['project_id'])
                or not isinstance(value['user_id'], str) or not re.fullmatch('u:[a-f0-9]{32}', value['user_id'])
                or type(value['generation']) is not int or not 1 <= value['generation'] < 2**63
                or type(value['expires']) not in (float, int) or not math.isfinite(value['expires'])):
            raise PlannerError('WORKSPACE_RUNTIME_INVALID', 'Некорректная идентичность IDE')
        if value['state'] != 'READY' or value['expires'] <= self.clock():
            raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'Исполнитель остановлен или его lease истёк')
        proof = value['attestation']
        if self.trusted_fixture:
            isolation = 'TRUSTED_LOCAL_FIXTURE'
        elif self.docker_host:
            if (not isinstance(proof, dict) or proof.get('kind') != 'docker'
                    or not all(re.fullmatch('[a-f0-9]{64}', str(proof.get(key, '')))
                               for key in ('container_id', 'environment_digest'))):
                raise PlannerError('WORKSPACE_ISOLATION_UNVERIFIED', 'Хост Docker не подтвердил IDE')
            isolation = 'DOCKER'
        elif (not isinstance(proof, dict) or proof.get('kind') != 'rootless-podman'
                or proof.get('kernel_verified') is not True or not re.fullmatch('[a-f0-9]{64}', str(proof.get('container_id', '')))
                or not re.fullmatch('[a-f0-9]{64}', str(proof.get('environment_digest', '')))):
            raise PlannerError('WORKSPACE_ISOLATION_UNVERIFIED', 'Нет подтверждения launcher для этой IDE')
        else:
            isolation = 'ROOTLESS_PODMAN'
        folder = value.get('folder', '/workspace/project')
        if not isinstance(folder, str) or not folder.startswith('/') or (not self.trusted_fixture and folder != '/workspace/project'):
            raise PlannerError('WORKSPACE_RUNTIME_INVALID', 'Недопустимая папка IDE')
        socket_path = self.socket_root / workspace_id / str(value['generation']) / 'ide.sock'
        if len(os.fsencode(socket_path)) >= 104:
            raise PlannerError('WORKSPACE_SOCKET_INVALID', 'Путь Unix socket слишком длинный')
        for path in (self.socket_root, socket_path.parent.parent, socket_path.parent):
            try:
                if path.is_symlink() or not path.is_dir():
                    raise PlannerError('WORKSPACE_SOCKET_INVALID', 'Недопустимый каталог Unix socket')
            except OSError:
                raise PlannerError('WORKSPACE_SOCKET_INVALID', 'Каталог Unix socket недоступен') from None
        return WorkspaceEndpoint(value['project_id'], workspace_id, value['user_id'], value['generation'],
            origin(self.origin_template.replace('{workspace_id}', workspace_id)), socket_path, folder,
            value['expires'], isolation, json.dumps(proof, sort_keys=True, separators=(',', ':')))

    @contextmanager
    def socket(self, endpoint):
        """Pin the inode before connect: a workspace may replace its socket path.

        Connecting through /proc/self/fd avoids a symlink/rename race into a
        host service such as Podman. No path from the HTTP caller enters here.
        """
        descriptors = []
        try:
            descriptor = os.open(self.socket_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(descriptor)
            for name in (endpoint.workspace_id, str(endpoint.generation)):
                descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                descriptors.append(descriptor)
            descriptor = os.open('ide.sock', os.O_PATH | os.O_NOFOLLOW, dir_fd=descriptor)
            descriptors.append(descriptor)
            info = os.fstat(descriptor)
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != self.editor_uid:
                raise PlannerError('WORKSPACE_SOCKET_INVALID', 'Нужен Unix socket владельца рабочей области')
            yield '/proc/self/fd/' + str(descriptor)
        except OSError:
            raise PlannerError('WORKSPACE_SOCKET_INVALID', 'Unix socket рабочей области недоступен') from None
        finally:
            for descriptor in reversed(descriptors):
                os.close(descriptor)

    def bootstrap(self, endpoint, token):
        """Private read-only credential mount; never place this file in project Git/CAS."""
        if self.bootstrap_root is None:
            return False
        self.bootstrap_root.mkdir(parents=True, mode=0o700, exist_ok=True)
        descriptors = []
        try:
            descriptor = os.open(self.bootstrap_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(descriptor)
            for name in (endpoint.workspace_id, str(endpoint.generation)):
                info = os.fstat(descriptor)
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise PlannerError('WORKSPACE_BOOTSTRAP_UNSAFE', 'Каталог подключения должен быть личным каталогом службы')
                try: os.mkdir(name, mode=0o700, dir_fd=descriptor)
                except FileExistsError: pass
                descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                descriptors.append(descriptor)
            info = os.fstat(descriptor)
            if info.st_uid != self.editor_uid or info.st_mode & 0o077:
                raise PlannerError('WORKSPACE_BOOTSTRAP_UNSAFE', 'Каталог подключения небезопасен')
            credential_file = Path('/proc/self/fd') / str(descriptor) / 'connection.json'
            atomic_json(credential_file, {
                'origin': self.api_origin, 'project': endpoint.project_id, 'workspace': endpoint.workspace_id,
                'folder': endpoint.folder, 'token': token})
            if self.docker_host:
                os.chown(credential_file, self.editor_uid, self.editor_uid)
            return True
        except OSError:
            raise PlannerError('WORKSPACE_BOOTSTRAP_UNSAFE', 'Не удалось подготовить личное подключение IDE') from None
        finally:
            for descriptor in reversed(descriptors): os.close(descriptor)
