"""Resolve server-owned volume IDs and compile a fixed container invocation.

This module prepares a launch plan only. The controller authenticates requests
and verifies kernel gates before allowing the container entrypoint to continue.
"""

import os
import re
from pathlib import Path

from aps_app.launcher.protocol import attempt_identity
from planner.errors import PlannerError

IMAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[a-f0-9]{64}')


class LaunchPolicy:
    def __init__(self, value, *, executor='podman'):
        if executor not in {'podman', 'docker'}:
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Выберите Docker или Podman на узле запуска')
        self.executor = executor
        if not isinstance(value, dict) or set(value) != {'format_id', 'volumes_root', 'images', 'profiles'} or value['format_id'] != 'aps-launch-policy-1.0':
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Нужна политика launcher известной версии')
        root = Path(value['volumes_root'])
        if not root.is_absolute() or any(char in str(root) for char in (':', ',', '\n', '\0')) or root == Path('/'):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Нужен отдельный абсолютный корень томов')
        self.root = root.resolve()
        if self.root == Path('/') or any(char in str(self.root) for char in (':', ',', '\n', '\0')):
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Небезопасный корень томов после разрешения пути')
        self.images, self.profiles = value['images'], value['profiles']
        if not isinstance(self.images, dict) or not self.images or not isinstance(self.profiles, dict) or not self.profiles:
            raise PlannerError('LAUNCH_POLICY_INVALID', 'Нужны зарегистрированные images и profiles')
        for environment, image in self.images.items():
            if not re.fullmatch('[a-f0-9]{64}', environment) or not isinstance(image, str) or not IMAGE.fullmatch(image):
                raise PlannerError('LAUNCH_POLICY_INVALID', 'Образ закрепляется OCI digest и digest окружения')
        for name, profile in self.profiles.items():
            if (not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name) or not isinstance(profile, dict)
                    or set(profile) != {'cpu_count', 'rss_bytes', 'pids', 'wall_time_s', 'tmpfs_bytes'}
                    or any(type(number) is not int or not 0 < number < 2**63 for number in profile.values())
                    or profile['tmpfs_bytes'] > profile['rss_bytes']):
                raise PlannerError('LAUNCH_POLICY_INVALID', 'Некорректный профиль ресурсов')

    def _volume(self, job_id, generation, role):
        path = self.root
        for part in (job_id, str(generation), role):
            path = path / part
            if path.is_symlink():
                raise PlannerError('LAUNCH_VOLUME_UNSAFE', 'Символьные ссылки в путях томов запрещены')
        if not path.resolve().is_relative_to(self.root):
            raise PlannerError('LAUNCH_VOLUME_UNSAFE', 'Том выходит из разрешённого корня')
        return path

    def _container(self, payload, uid, gid, *, prefix, network):
        if payload['action'] != 'start':
            raise PlannerError('LAUNCH_ACTION_INVALID', 'План создаётся только для start; inspect/stop требуют существующей attempt receipt')
        image = self.images.get(payload['environment_digest'])
        profile = self.profiles.get(payload['profile_id'])
        if image is None or profile is None:
            raise PlannerError('LAUNCH_PROFILE_UNAVAILABLE', 'Окружение или профиль не зарегистрированы launcher')
        limits = payload['limits']
        if any(value > profile[key] for key, value in limits.items()):
            raise PlannerError('LAUNCH_LIMIT_EXCEEDED', 'Запрос превышает разрешённый профиль')
        uid, gid = os.geteuid() if uid is None else uid, os.getegid() if gid is None else gid
        if type(uid) is not int or uid <= 0 or type(gid) is not int or gid < 0:
            raise PlannerError('LAUNCH_ROOTLESS_REQUIRED', 'Launcher должен работать от непривилегированного пользователя')
        name = f'{prefix}-{payload["job_id"]}-{payload["generation"]}'
        if self.executor == 'docker':
            from aps_app.launcher.docker import arguments
            return image, name, arguments(name, payload, profile, uid, gid)
        arguments = ['podman', '--remote=false', 'create', '--name', name, '--pull=never', '--restart=no',
            '--log-driver=k8s-file', '--log-opt=max-size=1mb',
            '--network=' + network, '--pid=private', '--ipc=private', '--uts=private', '--cgroupns=private', '--cgroups=enabled',
            '--read-only=true', '--read-only-tmpfs=false', '--image-volume=ignore', '--cap-drop=ALL', '--security-opt=no-new-privileges',
            '--userns=keep-id', '--user', f'{uid}:{gid}', '--unsetenv-all', '--systemd=false',
            '--cpus', str(limits['cpu_count']), '--memory', str(limits['rss_bytes']), '--cgroup-conf=memory.swap.max=0',
            '--pids-limit', str(limits['pids']), '--timeout', str(limits['wall_time_s']),
            '--tmpfs', f'/tmp:rw,nosuid,nodev,noexec,size={min(profile["tmpfs_bytes"], limits["rss_bytes"])}']
        return image, name, arguments

    def plan(self, payload, *, uid=None, gid=None):
        """The caller supplies a payload returned by verify_request, never raw HTTP fields."""
        image, name, arguments = self._container(payload, uid, gid, prefix='aps-job', network='none')
        limits = payload['limits']
        identity = attempt_identity(payload)
        volumes = {role: self._volume(payload['job_id'], payload['generation'], role) for role in ('input', 'workspace')}
        docker = self.executor == 'docker'
        if docker:
            arguments += ['--mount', f'type=bind,src={volumes["input"]},dst=/input,readonly',
                          '--mount', f'type=bind,src={volumes["workspace"]},dst=/workspace',
                          '--entrypoint=/usr/bin/timeout', '--env', 'APS_SCRIPT_EXECUTOR=docker']
        else:
            arguments += ['--volume', f'{volumes["input"]}:/input:ro,Z', '--volume', f'{volumes["workspace"]}:/workspace:rw,Z',
                          '--entrypoint=/opt/venv/bin/python']
        arguments += ['--workdir=/workspace',
            '--label', f'aps.job_id={payload["job_id"]}', '--label', f'aps.generation={payload["generation"]}',
            '--label', f'aps.request_sha256={payload["request_sha256"]}', '--label', f'aps.launch_identity={identity}']
        environment = {'PATH': '/opt/venv/bin:/usr/bin:/bin', 'HOME': '/workspace/home', 'TMPDIR': '/tmp',
            'MPLCONFIGDIR': '/workspace/matplotlib', 'CUDA_VISIBLE_DEVICES': '',
            'MISSION_PLANNER_SOAP_ROOT': '/opt/aps/external/spacecraft/soap_runtime',
            'MISSION_PLANNER_PROCESS_CPUS': str(limits['cpu_count'])}
        environment.update({key: str(limits['cpu_count']) for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS',
            'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS', 'CMAKE_BUILD_PARALLEL_LEVEL')})
        for key, value in environment.items():
            arguments.extend(['--env', f'{key}={value}'])
        arguments.append(image)
        if docker:
            arguments.extend(['-k', '2s', str(limits['wall_time_s']) + 's', '/opt/venv/bin/python'])
        arguments.extend(['-I', '-B', '-m', 'aps_app.launcher.entrypoint', '--identity', identity,
            '--input', '/input', '--work', '/workspace/work', '--timeout', str(limits['wall_time_s'])])
        return {'format_id': 'aps-launch-plan-1.0', 'name': name, 'identity': identity, 'image': image, 'argv': arguments,
                'volume_paths': {key: str(path) for key, path in volumes.items()}, 'limits': dict(limits),
                'execution_status': 'NOT_STARTED', 'required_before_start': [
                    'durable nonce/attempt admission', 'namespace and cgroup probes',
                    'image availability and installed-runtime check', 'input hash/fencing verification',
                    'supervised start/stop and verified stop receipt']}
