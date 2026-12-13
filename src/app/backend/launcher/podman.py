"""Fixed local rootless Podman transport. No socket is exported to jobs or IDE."""

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from aps_app.jobs.offline.bundle import verify_bundle
from aps_app.launcher.entrypoint import GATE
from aps_app.launcher.kernel import inspect_kernel, read_usage, stopped_cgroup
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json


class PodmanDriver:
    def _run(self, arguments, *, allowed=(0,)):
        # Podman may create a systemd scope outside the caller's cgroup. Never
        # use the local verification guard to launch even a probe container.
        if 'aps-local-check-' in Path('/proc/self/cgroup').read_text():
            raise PlannerError('LAUNCH_LOCAL_GUARD', 'Podman actuator не запускается внутри local_check: вложенная cgroup не подтверждена')
        executable = shutil.which('podman')
        if not executable:
            raise PlannerError('LAUNCH_PODMAN_MISSING', 'Podman отсутствует в PATH службы launcher')
        environment = {key: value for key, value in os.environ.items() if key in
            {'PATH', 'HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'LANG', 'LC_ALL', 'TMPDIR'}}
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            try:
                result = subprocess.run([executable, '--remote=false', *arguments], env=environment,
                    stdin=subprocess.DEVNULL, stdout=output, stderr=errors, timeout=15, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise PlannerError('LAUNCH_TRANSPORT_UNCERTAIN', 'Команда Podman не подтверждена; повтор start запрещён') from error
            if result.returncode not in allowed:
                # Do not echo image configuration, local paths or credentials.
                raise PlannerError('LAUNCH_PODMAN_FAILED', f'Podman {arguments[0]} завершился с кодом {result.returncode}')
            output.seek(0)
            raw = output.read(1024**2 + 1)
            if len(raw) > 1024**2:
                raise PlannerError('LAUNCH_RESPONSE_TOO_LARGE', 'Ответ Podman превышает 1 MiB')
            return result.returncode, raw.decode()

    def check_host(self):
        if os.geteuid() == 0:
            raise PlannerError('LAUNCH_ROOTLESS_REQUIRED', 'Запуск от root запрещён')
        _, body = self._run(['info', '--format=json'])
        host = json.loads(body)['host']
        if host['security']['rootless'] is not True or host['cgroupVersion'] != 'v2' or host.get('serviceIsRemote') is not False:
            raise PlannerError('LAUNCH_HOST_UNSUPPORTED', 'Нужен локальный rootless Podman с cgroup v2')

    @staticmethod
    def check_directories(paths):
        for path in paths:
            mode = path.lstat()
            if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) & 0o022:
                raise PlannerError('LAUNCH_VOLUME_UNSAFE', 'Том должен быть каталогом владельца без посторонней записи')

    def check_image(self, image):
        code, _ = self._run(['image', 'exists', image], allowed=(0, 1))
        if code:
            raise PlannerError('LAUNCH_IMAGE_MISSING', 'Закреплённый образ не установлен; автоматическая загрузка запрещена')

    def prepare(self, plan, payload):
        self.check_host()
        inputs, workspace = [Path(plan['volume_paths'][role]) for role in ('input', 'workspace')]
        self.check_directories((inputs, workspace))
        if any(workspace.iterdir()) or (inputs / GATE).exists() or (inputs / GATE).is_symlink():
            raise PlannerError('LAUNCH_WORKSPACE_USED', 'Новая попытка требует пустой workspace и закрытый gate')
        request, bundle, _ = verify_bundle(inputs)
        environment = request.get('provenance', {}).get('environment', {})
        if (bundle['job_id'] != payload['job_id'] or bundle['fencing_token'] != payload['generation']
                or bundle['request_sha256'] != payload['request_sha256']
                or environment.get('manifest_digest') != payload['environment_digest']):
            raise PlannerError('LAUNCH_INPUT_CHANGED', 'Bundle не соответствует подписанной попытке/окружению')
        self.check_image(plan['image'])

    def create(self, plan):
        self._run(plan['argv'][2:])

    def start(self, container):
        self._run(['start', container])

    def stop(self, container):
        # A natural exit can race kill. Its return code is not stop evidence.
        self._run(['kill', '--signal=KILL', container], allowed=(0, 125))
        self._run(['wait', container])

    def inspect(self, plan, container):
        name = container or plan['name']
        code, _ = self._run(['container', 'exists', name], allowed=(0, 1))
        if code:
            return None
        _, body = self._run(['container', 'inspect', name])
        values = json.loads(body)
        if not isinstance(values, list) or len(values) != 1:
            raise PlannerError('LAUNCH_INSPECT_INVALID', 'Ожидался один контейнер')
        value = values[0]
        identifier = value['Id']
        labels = value['Config']['Labels']
        if (not re.fullmatch('[a-f0-9]{64}', identifier) or (container and identifier != container)
                or value['Name'] != plan['name'] or labels.get('aps.launch_identity') != plan['identity']
                or value['ImageName'] != plan['image']):
            raise PlannerError('LAUNCH_CONTAINER_REPLACED', 'Контейнер, образ или labels не соответствуют ledger')
        state = value['State']
        if type(state['Running']) is not bool or type(state['Pid']) is not int:
            raise PlannerError('LAUNCH_INSPECT_INVALID', 'Некорректное состояние Podman')
        return {'id': identifier, 'running': state['Running'], 'status': state['Status'], 'pid': state['Pid'],
            'exit_code': state['ExitCode'], 'oom_killed': state['OOMKilled']}

    def verify_kernel(self, plan, snapshot):
        return inspect_kernel(snapshot['pid'], plan['limits'])

    def usage(self, record):
        return read_usage(record['kernel']) if record.get('kernel') else None

    def authorize(self, plan):
        path = Path(plan['volume_paths']['input']) / GATE
        value = {'format_id': 'aps-launch-gate-1.0', 'identity': plan['identity']}
        if path.exists() or path.is_symlink():
            if path.is_symlink() or path.stat().st_size > 4096 or json.loads(path.read_text()) != value:
                raise PlannerError('LAUNCH_GATE_CHANGED', 'Испорчено разрешение запуска')
        else:
            atomic_json(path, value)

    def stopped(self, record, snapshot):
        if snapshot['running'] or snapshot['pid'] != 0 or snapshot['status'] not in {'exited', 'stopped', 'created'}:
            raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Служба не подтвердила остановку контейнера')
        if snapshot['status'] == 'created':
            if record['phase'] != 'STOPPING':
                raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Созданный контейнер ещё не выведен из обращения')
            # Removing an unstarted ID fences a delayed/in-flight start command.
            self._run(['rm', snapshot['id']])
            if self.inspect(record['plan'], snapshot['id']) is not None:
                raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Созданный контейнер не удалён')
            proof = {'method': 'unstarted-container-removed'}
        elif record['kernel']:
            proof = stopped_cgroup(record['kernel'])
        elif not record['gate_opened']:
            proof = {'method': 'entrypoint-exited-before-authorization'}
        else:
            raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Нет kernel evidence разрешённого вычислителя')
        return {**proof, 'container_id': snapshot['id'], 'exit_code': snapshot['exit_code'], 'oom_killed': snapshot['oom_killed']}
