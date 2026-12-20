"""Coordinator bridge to the signed launcher and the existing output collector.

This module owns no queue or execution engine. It stages the pinned envelope,
binds a launcher attempt and requires a verified stop receipt before collection.
"""

import math
import os
import time
from pathlib import Path

from aps_app.jobs.offline.bundle import prepare_bundle, read_json, verify_bundle
from aps_app.launcher.protocol import attempt_identity, bounded_json, load_key, send_request
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest

CLAIM = 'container-claim.json'


def claim_file(generation):
    return f'container-attempts/{generation}.json'


class ContainerExecutor:
    def __init__(self, launcher, *, profile_id):
        self.launcher, self.profile_id = launcher, profile_id
        if profile_id not in launcher.policy.profiles:
            raise PlannerError('LAUNCH_PROFILE_UNAVAILABLE', 'Профиль coordinator не зарегистрирован launcher')

    @classmethod
    def from_config(cls, path, *, executor='podman'):
        from aps_app.launcher.policy import LaunchPolicy
        value = bounded_json(Path(path), 65536)
        common = {'format_id', 'policy', 'key_file', 'profile_id'}
        if (not isinstance(value, dict) or set(value) not in (common | {'state'}, common | {'socket'})
                or value['format_id'] != 'aps-coordinator-launcher-1.0'
                or any(not isinstance(value[key], str) or not Path(value[key]).is_absolute()
                       for key in ('policy', 'key_file', 'socket' if 'socket' in value else 'state'))):
            raise PlannerError('LAUNCH_CONFIG_INVALID', 'Нужна серверная конфигурация launcher с абсолютными путями')
        policy = LaunchPolicy(bounded_json(Path(value['policy']), 1024**2), executor=executor)
        key = load_key(value['key_file'])
        if 'socket' in value:
            if executor == 'docker':
                raise PlannerError('LAUNCH_CONFIG_INVALID', 'Для Docker задайте локальный каталог state')
            from aps_app.launcher.protocol.socket_transport import SocketLauncher
            launcher = SocketLauncher(policy, key, value['socket'])
        else:
            from aps_app.launcher.controller import Launcher
            from aps_app.launcher.store import LaunchStore
            if executor == 'docker':
                from aps_app.launcher.docker import DockerDriver as Driver
            else:
                from aps_app.launcher.podman import PodmanDriver as Driver
            launcher = Launcher(policy, LaunchStore(value['state']), Driver(), key)
        return cls(launcher, profile_id=value['profile_id'])

    def call(self, binding, action):
        receipt = send_request(self.launcher, binding, action, ttl=60)
        if (receipt.get('job_id') != binding['job_id'] or receipt.get('generation') != binding['generation']
                or receipt.get('phase') not in {'ADMITTED', 'CREATING', 'CREATED', 'STARTING', 'RUNNING', 'STOPPING', 'STOPPED'}):
            raise PlannerError('LAUNCH_RESPONSE_INVALID', 'Receipt относится к другой попытке')
        return receipt

    def paths(self, binding):
        policy = self.launcher.policy
        return {role: policy._volume(binding['job_id'], binding['generation'], role) for role in ('input', 'workspace')}

    def prepare(self, store, jobs, job, keeper):
        request = jobs.read_request(job, control=keeper.check)
        if keeper.previous.get('cpu_time_s', 0.) is None or keeper.previous.get('cpu_accounting_complete') is False:
            raise PlannerError('LAUNCH_USAGE_UNCONFIRMED', 'Прежняя попытка не сохранила CPU accounting; автоматический resume запрещён')
        environment = request.get('provenance', {}).get('environment', {})
        if not environment.get('manifest_digest'):
            raise PlannerError('LAUNCH_ENVIRONMENT_REQUIRED', 'Выберите утверждённое окружение с закреплённым образом')
        from aps_app.projects.catalogue.manifest import validate_environment
        manifest = read_json(store.project_path(job['project_id']), ArtifactRef.from_dict(environment['manifest_ref']).relative_path, max_bytes=16 * 1024**2)
        validate_environment(manifest)
        if (manifest['digest'] != environment['manifest_digest'] or not manifest['image_ref']
                or self.launcher.policy.images.get(manifest['digest']) != manifest['image_ref']):
            raise PlannerError('LAUNCH_ENVIRONMENT_IMAGE_MISMATCH', 'Launcher должен использовать образ утверждённого окружения')
        limits = request['attributes']['compute_budget']
        remaining = math.floor(limits['wall_time_s'] - keeper.previous.get('wall_time_s', 0.)
                               - (time.monotonic() - keeper.started))
        if remaining < 1:
            raise PlannerError('COMPUTE_BUDGET_EXHAUSTED', 'Не осталось целой секунды для контейнера')
        binding = {'format_id': 'aps-launcher-request-1.0', 'job_id': job['id'], 'generation': job['fencing_token'],
            'request_sha256': digest(request), 'environment_digest': environment['manifest_digest'],
            'profile_id': self.profile_id,
            'volumes': {role: f'{job["id"]}.{job["fencing_token"]}.{role}' for role in ('input', 'workspace')},
            'limits': {'cpu_count': int(limits['cpu_count']), 'rss_bytes': int(limits['rss_bytes']),
                'pids': self.launcher.policy.profiles[self.profile_id]['pids'], 'wall_time_s': remaining}}
        # Plan validation precedes filesystem writes or launch intent.
        self.launcher.policy.plan(binding | {'action': 'start'})
        directory = store.project_path(job['project_id']) / 'runs' / job['id']
        claim_path = directory / claim_file(job['fencing_token'])
        if claim_path.exists():
            raise PlannerError('LAUNCH_ATTEMPT_EXISTS', 'Попытка уже подготовлена; требуется inspect/stop прежней попытки')
        paths = self.paths(binding)
        for path in (self.launcher.policy.root, paths['input'].parent):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths['workspace'].mkdir(mode=0o700)
        prepare_bundle(store, jobs, job, paths['input'], control=keeper.check)
        if request['operation'] == 'run_script':
            from aps_app.scripts.bundle import stage_code
            from planner.domain import MissionProject
            from planner.storage.payloads import hydrate
            _, _, snapshot = verify_bundle(paths['input'], control=keeper.check)
            source = MissionProject.from_dict(snapshot).get_item(request['object_name'])
            source = hydrate(source, store, job['project_id'])
            stage_code(paths['input'], store, job['project_id'], source.data)
        keeper.check()
        binding['limits']['wall_time_s'] = math.floor(limits['wall_time_s'] - keeper.previous.get('wall_time_s', 0.)
                                                      - (time.monotonic() - keeper.started))
        if binding['limits']['wall_time_s'] < 1:
            raise PlannerError('COMPUTE_BUDGET_EXHAUSTED', 'Подготовка исчерпала время контейнера')
        claim = {'format_id': 'aps-container-claim-1.0', 'binding': binding,
            'identity': attempt_identity(binding), 'coordinator_boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'coordinator_pid': os.getpid(), 'started_monotonic': keeper.started,
            'prior_usage': {'wall_time_s': keeper.previous.get('wall_time_s', 0.),
                'cpu_time_s': keeper.previous.get('cpu_time_s', 0.),
                'cpu_accounting_complete': keeper.previous.get('cpu_accounting_complete', True)}, 'stop_receipt': None}
        # Recovery recognizes container ownership before a start can be issued.
        with jobs.publication_guard(job['id'], job['token'], generation=job['fencing_token']):
            claim_path.parent.mkdir(mode=0o700, exist_ok=True)
            atomic_json(claim_path, claim)
            atomic_json(directory / CLAIM, {'format_id': 'aps-container-owner-1.0'})
        return claim

    def observe(self, store, job, claim, action):
        if (claim['binding']['job_id'] != job['id'] or claim['binding']['generation'] != job['fencing_token']
                or claim['identity'] != attempt_identity(claim['binding'])):
            raise PlannerError('LAUNCH_INPUT_CHANGED', 'Управление относится к другой попытке')
        receipt = self.call(claim['binding'], action)
        if receipt['phase'] == 'STOPPED':
            if not isinstance(receipt.get('stop_proof'), dict) or not receipt['stop_proof'].get('method'):
                raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Нет подтверждения остановки контейнера')
            directory = store.project_path(job['project_id']) / 'runs' / job['id']
            atomic_json(directory / claim_file(job['fencing_token']), claim | {'stop_receipt': receipt})
        return receipt

    def collect(self, store, jobs, job, claim, receipt):
        if (receipt.get('phase') != 'STOPPED' or not receipt.get('stop_proof')
                or receipt.get('identity') != claim['identity']):
            raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Нужен согласованный stop receipt')
        paths = self.paths(claim['binding'])
        _, bundle, _ = verify_bundle(paths['input'])
        if bundle['request_sha256'] != claim['binding']['request_sha256']:
            raise PlannerError('LAUNCH_INPUT_CHANGED', 'Закреплённый bundle изменился')
        from aps_app.jobs.offline.output_collector import collect_bundle
        return collect_bundle(store, jobs, job, paths['input'], paths['workspace'] / 'work', executor_stopped=True, release_inputs=True)
