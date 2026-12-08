"""Controller fault injection tests use a fake runtime, never claim Podman acceptance."""

import json
import uuid
from copy import deepcopy

import pytest
from aps_app.launcher.controller import Launcher
from aps_app.launcher.entrypoint import GATE, wait_for_gate
from aps_app.launcher.kernel import read_limits
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.protocol import sign_request, verify_response
from aps_app.launcher.store import LaunchStore

from planner.errors import PlannerError

from .test_launcher_policy import KEY


class Runtime:
    """A deterministic container transport with explicit crash boundaries."""
    def __init__(self):
        self.snapshot = None
        self.creates = self.starts = self.gates = 0
        self.fail = None
        self.limits_ok = True
        self.descendants = False

    def prepare(self, plan, payload):
        pass

    def inspect(self, plan, container):
        return deepcopy(self.snapshot)

    def create(self, plan):
        self.creates += 1
        self.snapshot = {'id': 'e' * 64, 'running': False, 'status': 'created', 'pid': 0, 'exit_code': 0, 'oom_killed': False}
        if self.fail == 'create-response':
            raise RuntimeError('lost create response')

    def start(self, container):
        self.starts += 1
        if self.fail == 'before-start':
            raise RuntimeError('crash before start call')
        self.snapshot.update(running=True, status='running', pid=123)
        if self.fail == 'start-response':
            raise RuntimeError('lost start response')

    def stop(self, container):
        self.snapshot.update(running=False, status='exited', pid=0, exit_code=137)

    def verify_kernel(self, plan, snapshot):
        if not self.limits_ok:
            raise PlannerError('0596_LAUNCH_LIMITS_UNCONFIRMED', 'fake missing hard limit')
        return {'pid': 123, 'method': 'fake-runtime-for-unit-test'}

    def authorize(self, plan):
        self.gates += 1
        if self.fail == 'gate-response':
            raise RuntimeError('crash after gate publication')

    def usage(self, record):
        return {'cpu_time_s': .01, 'memory_peak_bytes': 1024, 'processes': 1, 'oom_kill': 0}

    def stopped(self, record, snapshot):
        if self.descendants:
            raise PlannerError('0626_LAUNCH_STOP_UNCONFIRMED', 'fake surviving descendant')
        return {'method': 'fake-runtime-for-unit-test', 'container_id': snapshot['id']}


@pytest.fixture
def rig(tmp_path, policy):
    runtime = Runtime()
    state = tmp_path / 'state'
    def restart():
        return Launcher(LaunchPolicy(policy), LaunchStore(state), runtime, KEY)
    return runtime, restart


def call(launcher, request, **changes):
    payload = request | {'nonce': uuid.uuid4().hex} | changes
    response = launcher.handle(sign_request(payload, KEY), now=1001)
    return verify_response(response, payload, KEY)


def test_restart_retry_and_replay_never_create_a_second_executor(rig, request_payload):
    runtime, restart = rig
    launcher = restart()
    packet = sign_request(request_payload, KEY)
    result = verify_response(launcher.handle(packet, now=1001), request_payload, KEY)
    assert result['phase'] == 'RUNNING' and result['gate_opened']
    with pytest.raises(PlannerError, match='LAUNCH_REPLAY'):
        restart().handle(packet, now=1001)
    assert call(restart(), request_payload)['container_id'] == result['container_id']
    assert (runtime.creates, runtime.starts) == (1, 1)
    with pytest.raises(PlannerError, match='LAUNCH_CONFLICT'):
        call(restart(), request_payload, request_sha256='f' * 64)


@pytest.mark.parametrize('failure', ['create-response', 'start-response', 'gate-response'])
def test_lost_response_reconciles_durable_intent_without_repeating_effect(rig, request_payload, failure):
    runtime, restart = rig
    runtime.fail = failure
    with pytest.raises(RuntimeError):
        call(restart(), request_payload)
    runtime.fail = None
    assert call(restart(), request_payload)['phase'] == 'RUNNING'
    assert (runtime.creates, runtime.starts) == (1, 1)


def test_uncertain_unstarted_attempt_requires_stop_instead_of_retry(rig, request_payload):
    runtime, restart = rig
    runtime.fail = 'before-start'
    with pytest.raises(RuntimeError):
        call(restart(), request_payload)
    with pytest.raises(PlannerError, match='LAUNCH_START_UNCERTAIN'):
        call(restart(), request_payload)
    assert call(restart(), request_payload, action='stop')['phase'] == 'STOPPED'
    assert call(restart(), request_payload)['phase'] == 'STOPPED'
    assert runtime.starts == 1 and runtime.gates == 0


def test_new_generation_waits_for_actual_stop_and_old_generation_is_fenced(rig, request_payload):
    runtime, restart = rig
    call(restart(), request_payload)
    next_generation = request_payload | {'generation': 2,
        'volumes': {role: f'{request_payload["job_id"]}.2.{role}' for role in ('input', 'workspace')}}
    with pytest.raises(PlannerError, match='LAUNCH_PREVIOUS_ACTIVE'):
        call(restart(), next_generation)
    runtime.descendants = True
    with pytest.raises(PlannerError, match='LAUNCH_STOP_UNCONFIRMED'):
        call(restart(), request_payload, action='stop')
    with pytest.raises(PlannerError, match='LAUNCH_PREVIOUS_ACTIVE'):
        call(restart(), next_generation)
    runtime.descendants = False
    assert call(restart(), request_payload, action='inspect')['phase'] == 'STOPPED'
    runtime.snapshot = None
    assert call(restart(), next_generation)['phase'] == 'RUNNING'
    with pytest.raises(PlannerError, match='LAUNCH_STALE'):
        call(restart(), request_payload, action='stop')
    assert runtime.starts == 2


def test_failed_kernel_gate_cannot_authorize_code(rig, request_payload):
    runtime, restart = rig
    runtime.limits_ok = False
    with pytest.raises(PlannerError, match='LAUNCH_LIMITS_UNCONFIRMED'):
        call(restart(), request_payload)
    assert runtime.gates == 0
    receipt = call(restart(), request_payload, action='inspect')
    assert receipt['phase'] == 'STARTING' and not receipt['gate_opened']
    assert call(restart(), request_payload, action='stop')['phase'] == 'STOPPED'


def test_missing_container_is_not_stop_proof(rig, request_payload):
    runtime, restart = rig
    call(restart(), request_payload)
    runtime.snapshot = None
    for action in ('start', 'stop', 'inspect'):
        with pytest.raises(PlannerError, match='LAUNCH_CONTAINER_LOST'):
            call(restart(), request_payload, action=action)
    assert runtime.starts == 1


def test_stop_before_start_durably_fences_delayed_start(rig, request_payload):
    runtime, restart = rig
    stopped = call(restart(), request_payload, action='stop')
    assert stopped['phase'] == 'STOPPED' and stopped['stop_proof']['method'] == 'no-create-intent'
    assert call(restart(), request_payload)['phase'] == 'STOPPED'
    assert (runtime.creates, runtime.starts, runtime.gates) == (0, 0, 0)
    with pytest.raises(PlannerError, match='LAUNCH_CONFLICT'):
        call(restart(), request_payload, request_sha256='f' * 64)


def test_per_job_lock_serializes_separate_launcher_instances(rig, request_payload):
    _, restart = rig
    first, second = restart(), restart()
    with first.store.lock(request_payload['job_id']), pytest.raises(PlannerError, match='LAUNCH_BUSY'):
        call(second, request_payload)
    assert call(second, request_payload)['phase'] == 'RUNNING'


def test_response_cannot_be_reused_for_another_request(rig, request_payload):
    _, restart = rig
    result = restart().handle(sign_request(request_payload, KEY), now=1001)
    with pytest.raises(PlannerError, match='LAUNCH_RESPONSE_INVALID'):
        verify_response(result, request_payload | {'nonce': uuid.uuid4().hex}, KEY)
    result['payload']['receipt']['phase'] = 'STOPPED'
    with pytest.raises(PlannerError, match='LAUNCH_RESPONSE_INVALID'):
        verify_response(result, request_payload, KEY)


def test_entrypoint_requires_exact_read_only_gate(tmp_path):
    with pytest.raises(TimeoutError):
        wait_for_gate(tmp_path, 'expected', .01)
    path = tmp_path / GATE
    path.write_text(json.dumps({'format_id': 'aps-launch-gate-1.0', 'identity': 'different'}))
    with pytest.raises(RuntimeError):
        wait_for_gate(tmp_path, 'expected', .01)
    path.write_text(json.dumps({'format_id': 'aps-launch-gate-1.0', 'identity': 'expected'}))
    assert wait_for_gate(tmp_path, 'expected', .01) is None


@pytest.mark.parametrize(('filename', 'bad'), [('memory.max', 'max'), ('memory.swap.max', '1'),
    ('pids.max', '129'), ('cpu.max', '200000 100000')])
def test_kernel_limits_are_read_from_files_not_requested_values(tmp_path, filename, bad):
    limits = {'rss_bytes': 1024, 'pids': 128, 'cpu_count': 1}
    for name, value in {'memory.max': '1024', 'memory.swap.max': '0', 'pids.max': '128', 'cpu.max': '100000 100000'}.items():
        (tmp_path / name).write_text(value)
    assert read_limits(tmp_path, limits)['memory_max'] == 1024
    (tmp_path / filename).write_text(bad)
    with pytest.raises(PlannerError, match='LAUNCH_LIMITS_UNCONFIRMED'):
        read_limits(tmp_path, limits)


def test_real_driver_refuses_to_escape_local_guard():
    with pytest.raises(PlannerError, match='LAUNCH_LOCAL_GUARD'):
        PodmanDriver()._run(['info', '--format=json'])


def test_kernel_usage_reports_counters_and_missing_final_sample(monkeypatch):
    from pathlib import Path

    from aps_app.launcher.kernel import read_usage
    prefix = '/sys/fs/cgroup/aps-fixture-usage'
    proof = {'cgroup': prefix, 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
    original = Path.read_text
    values = {'cpu.stat': 'usage_usec 250\n', 'memory.events': 'oom_kill 0\n',
              'memory.peak': '4096', 'pids.current': '2'}
    def read(path, *args, **kwargs):
        if str(path).startswith(prefix + '/'):
            if path.name not in values:
                raise FileNotFoundError(path)
            return values[path.name]
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    assert read_usage(proof) == {'cpu_time_s': .00025, 'memory_peak_bytes': 4096, 'processes': 2, 'oom_kill': 0}
    values['memory.peak'] = 'broken'
    with pytest.raises(PlannerError, match='LAUNCH_USAGE_UNCONFIRMED'):
        read_usage(proof)
    values.clear()
    assert read_usage(proof) is None
