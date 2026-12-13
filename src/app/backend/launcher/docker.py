"""Local Docker Engine for isolated APS scripts on a trusted Linux worker."""

import json
import os
from pathlib import Path
import re
import subprocess

from aps_app.launcher.kernel import inspect_kernel, read_usage
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.protocol import attempt_identity
from planner.errors import PlannerError

ENGINE = ['docker', '--context', 'default']


def _slice(identity):
    return 'apsjob' + identity + '.slice'


def arguments(name, payload, profile, uid, gid):
    limits = payload['limits']
    memory = str(limits['rss_bytes'])
    return [*ENGINE, 'create', '--name', name, '--pull=never', '--restart=no', '--no-healthcheck',
            '--network=none', '--ipc=private', '--cgroupns=private', '--read-only', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--user', f'{uid}:{gid}', '--log-driver=none',
            '--cgroup-parent', _slice(attempt_identity(payload)), '--cpus', str(limits['cpu_count']),
            '--memory', memory, '--memory-swap', memory, '--pids-limit', str(limits['pids']),
            '--tmpfs', f'/tmp:rw,nosuid,nodev,noexec,size={min(profile["tmpfs_bytes"], limits["rss_bytes"])}']


class DockerDriver(PodmanDriver):
    """Reuse bundle checks, gate and stop proof. Do not mount the daemon socket."""

    def _run(self, arguments, *, allowed=(0,)):
        env = {key: os.environ[key] for key in ('HOME', 'PATH', 'LANG') if key in os.environ}
        try:
            result = subprocess.run([*ENGINE, *arguments], env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15, text=True)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PlannerError('LAUNCH_TRANSPORT_UNCERTAIN', 'Нет ответа Docker. Сверьте состояние задания.') from error
        if result.returncode not in allowed:
            raise PlannerError('LAUNCH_INVALID', f'Docker не выполнил команду {arguments[0]}')
        return result.returncode, result.stdout

    def check_host(self):
        _, status = self._run(['info', '--format', '{{.CgroupDriver}} {{.CgroupVersion}}'])
        if os.geteuid() == 0 or status.strip() != 'systemd 2':
            raise PlannerError('LAUNCH_HOST_UNSUPPORTED', 'Нужны обычный пользователь, Docker, systemd и cgroup v2')

    def check_image(self, image):
        result, body = self._run(['image', 'inspect', '--format', '{{json .Config.Volumes}}', image], allowed=(0, 1))
        if result:
            raise PlannerError('LAUNCH_IMAGE_MISSING', 'Установите утверждённый образ Docker на узле запуска')
        if json.loads(body):
            raise PlannerError('LAUNCH_VOLUME_UNSAFE', 'Образ задания не должен объявлять дополнительные тома')

    def create(self, plan):
        if plan['argv'][:4] != [*ENGINE, 'create']:
            raise PlannerError('LAUNCH_POLICY_INVALID', 'План предназначен для другого исполнителя')
        limits = plan['limits']
        if 'aps-local-check-' in Path('/proc/self/cgroup').read_text() and (
                limits['cpu_count'] > 1 or limits['rss_bytes'] > 1024**3 or limits['pids'] > 128
                or limits['wall_time_s'] > 60):
            raise PlannerError('LAUNCH_LOCAL_GUARD', 'Задание превышает пределы локальной проверки')
        self._run(plan['argv'][len(ENGINE):])

    def stop(self, container):
        self._run(['kill', container], allowed=(0, 1))
        self._run(['wait', container])

    def inspect(self, plan, container):
        _, output = self._run(['ps', '-aq', '--no-trunc', '--filter', 'name=^/' + plan['name'] + '$'])
        if not output.strip():
            return None
        if not re.fullmatch('[a-f0-9]{64}', output.strip()) or container and container != output.strip():
            raise PlannerError('LAUNCH_CONTAINER_REPLACED', 'Сменился контейнер задания')
        _, body = self._run(['container', 'inspect', output.strip()])
        data, = json.loads(body)
        config, host, state = data['Config'], data['HostConfig'], data['State']
        if (data['Id'] != output.strip() or data['Name'] != '/' + plan['name']
                or config['Image'] != plan['image'] or config['Labels'].get('aps.launch_identity') != plan['identity']):
            raise PlannerError('LAUNCH_CONTAINER_REPLACED', 'Проверьте образ и привязку контейнера к попытке')
        expected = {('/' + role, path, role == 'workspace') for role, path in plan['volume_paths'].items()}
        mounts = data['Mounts']
        if (len(mounts) != 2 or {(m['Destination'], m['Source'], m['RW']) for m in mounts if m['Type']=='bind'} != expected
                or host['NetworkMode'] != 'none' or not host['ReadonlyRootfs'] or host['Privileged']
                or host['CgroupParent'] != _slice(plan['identity']) or config['User'] != f'{os.geteuid()}:{os.getegid()}'):
            raise PlannerError('LAUNCH_PRIVILEGES_UNCONFIRMED', 'Проверьте тома, доступ и сеть Docker')
        return {'id': data['Id'], 'running': state['Running'], 'status': state['Status'], 'pid': state['Pid'],
                'exit_code': state['ExitCode'], 'oom_killed': state['OOMKilled']}

    def verify_kernel(self, plan, snapshot):
        proof = inspect_kernel(snapshot['pid'], plan['limits'], docker=True)
        proof['executor'] = 'docker'
        self._accounting_group(proof, plan['identity'])
        return proof

    @staticmethod
    def _accounting_group(proof, identity):
        # Docker removes its scope at exit. Only this attempt owns the parent slice.
        parent = Path(proof['cgroup']).parent
        if parent != Path('/sys/fs/cgroup') / _slice(identity):
            raise PlannerError('LAUNCH_CGROUP_INVALID', 'Нет отдельной группы учёта для попытки Docker')
        return parent

    def usage(self, record):
        if not record.get('kernel'):
            return None
        proof = record['kernel']
        parent = self._accounting_group(proof, record['identity'])
        return read_usage(proof | {'cgroup': str(parent)})
