"""Runtime-only container authorization; caller JSON cannot create this context."""

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from aps_app.jobs.offline.bundle import regular_path
from aps_app.launcher.entrypoint import GATE
from planner.errors import PlannerError

_container = ContextVar('aps_container', default=None)
_job = ContextVar('aps_job', default=None)


def validate_container(input_root, identity):
    """Complement the host's kernel checks; the read-only gate is host-owned."""
    root = Path(input_root).resolve()
    gate = regular_path(root, GATE)
    if gate.stat().st_size > 4096 or json.loads(gate.read_text()) != {'format_id': 'aps-launch-gate-1.0', 'identity': identity}:
        raise PlannerError('SCRIPT_ISOLATION_REQUIRED', 'Нет согласованного разрешения launcher')
    mappings = [tuple(int(item) for item in line.split()) for line in Path('/proc/self/uid_map').read_text().splitlines()]
    docker = os.environ.get('APS_SCRIPT_EXECUTOR') == 'docker'
    if docker:
        status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
        if (root != Path('/input') or not Path('/.dockerenv').exists()
                or int(status['NoNewPrivs']) != 1 or int(status['CapBnd'], 16) != 0
                or int(status['Seccomp']) != 2 or set(os.listdir('/sys/class/net')) != {'lo'}):
            raise PlannerError('SCRIPT_ISOLATION_REQUIRED', 'Проверьте изоляцию сети и процесса Docker')
    if (os.geteuid() == 0 or (not docker and mappings == [(0, 0, 4294967295)])
            or not os.statvfs(root).f_flag & os.ST_RDONLY or not os.statvfs('/').f_flag & os.ST_RDONLY):
        raise PlannerError('SCRIPT_ISOLATION_REQUIRED', 'Нужны непривилегированный процесс и доступ к корню и входам только для чтения')


@contextmanager
def container_scope(input_root, identity):
    validate_container(input_root, identity)
    token = _container.set({'identity': identity, 'input_root': Path(input_root).resolve()})
    try:
        yield
    finally:
        _container.reset(token)


def executor_kind():
    if not _container.get():
        return 'offline-process'
    return 'docker' if os.environ.get('APS_SCRIPT_EXECUTOR') == 'docker' else 'podman'


@contextmanager
def job_scope(request, work_root, *, input_root=None):
    container = _container.get()
    sandbox = (not container and request.get('execution_requirements', {}).get('executor') == 'sandbox'
               and os.environ.get('APS_SCRIPT_EXECUTOR') == 'sandbox')
    token = _job.set({'request': request, 'work_root': Path(work_root).resolve(), 'sandbox': sandbox,
                      'input_root': input_root if sandbox else container and container['input_root']})
    try:
        yield
    finally:
        _job.reset(token)


def script_context():
    current = _job.get()
    if not current or not current['input_root'] or current['request']['operation'] != 'run_script':
        raise PlannerError('SCRIPT_ISOLATION_REQUIRED', 'Для пользовательской программы нужен изолированный исполнитель')
    return current
