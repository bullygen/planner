"""Podman JSON/command contracts only; these fixtures do not run a container."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from aps_app.launcher.kernel import inspect_kernel
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.policy import LaunchPolicy

from planner.errors import PlannerError


@pytest.fixture
def transport(request_payload, policy):
    plan = LaunchPolicy(policy).plan(request_payload)
    value = {'Id': 'a' * 64, 'Name': plan['name'], 'ImageName': plan['image'],
        'Config': {'Labels': {'aps.launch_identity': plan['identity']}},
        'State': {'Running': True, 'Status': 'running', 'Pid': 123, 'ExitCode': 0, 'OOMKilled': False}}
    driver = PodmanDriver()
    commands = []
    def run(arguments, *, allowed=(0,)):
        commands.append(arguments)
        if arguments[:2] == ['container', 'inspect']:
            return 0, json.dumps([value])
        return 0, ''
    driver._run = run
    return driver, plan, value, commands


def test_native_inspect_pins_name_id_image_and_identity(transport):
    driver, plan, value, _ = transport
    assert driver.inspect(plan, None) == {'id': 'a' * 64, 'running': True, 'status': 'running',
        'pid': 123, 'exit_code': 0, 'oom_killed': False}
    for field in ('Id', 'Name', 'ImageName'):
        original = value[field]
        value[field] = 'unexpected'
        with pytest.raises(PlannerError, match='LAUNCH_CONTAINER_REPLACED'):
            driver.inspect(plan, None)
        value[field] = original
    value['Config']['Labels']['aps.launch_identity'] = 'other-attempt'
    with pytest.raises(PlannerError, match='LAUNCH_CONTAINER_REPLACED'):
        driver.inspect(plan, None)


def test_stop_uses_only_the_bound_id_and_no_global_kill(transport):
    driver, _, _, commands = transport
    driver.stop('a' * 64)
    assert commands == [['kill', '--signal=KILL', 'a' * 64], ['wait', 'a' * 64]]


def test_unstarted_container_must_be_removed_before_stop_proof(transport):
    driver, plan, value, commands = transport
    value['State'].update(Running=False, Pid=0, Status='created')
    snapshot = driver.inspect(plan, None)
    record = {'phase': 'STOPPING', 'plan': plan, 'kernel': None, 'gate_opened': False}
    # A successful rm return alone is insufficient when the ID still exists.
    with pytest.raises(PlannerError, match='LAUNCH_STOP_UNCONFIRMED'):
        driver.stopped(record, snapshot)
    assert ['rm', snapshot['id']] in commands
    driver.inspect = lambda *args: None
    assert driver.stopped(record, snapshot)['method'] == 'unstarted-container-removed'


def test_stop_proof_needs_kernel_evidence_after_gate_opened(transport):
    driver, plan, value, _ = transport
    value['State'].update(Running=False, Pid=0, Status='exited')
    snapshot = driver.inspect(plan, None)
    record = {'phase': 'RUNNING', 'plan': plan, 'kernel': None, 'gate_opened': True}
    with pytest.raises(PlannerError, match='LAUNCH_STOP_UNCONFIRMED'):
        driver.stopped(record, snapshot)
    record['gate_opened'] = False
    assert driver.stopped(record, snapshot)['method'] == 'entrypoint-exited-before-authorization'


def test_authorization_is_idempotent_and_rejects_a_changed_gate(transport):
    driver, plan, _, _ = transport
    path = Path(plan['volume_paths']['input'])
    path.mkdir(parents=True)
    driver.authorize(plan)
    driver.authorize(plan)
    changed = deepcopy(plan)
    changed['identity'] = 'different'
    with pytest.raises(PlannerError, match='LAUNCH_GATE_CHANGED'):
        driver.authorize(changed)


def test_host_process_does_not_pass_container_namespace_probe():
    import os
    with pytest.raises(PlannerError, match='LAUNCH_NAMESPACE_UNCONFIRMED'):
        inspect_kernel(os.getpid(), {'cpu_count': 1, 'rss_bytes': 1024**3, 'pids': 128})
