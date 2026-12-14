"""Trusted local protocol launcher, using installed packages and the existing supervisor.

The offline planner is trusted. RunScript confines its separate Python child
before giving it access to the project program.
"""

import os
import sys
from importlib import metadata
from pathlib import Path

import aps_app
import planner
from aps_app.jobs.offline.bundle import prepare_bundle, read_json
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json


def prepare_process(store, jobs, job, directory, limits, requirements, marker, *, control=None):
    for name, module, filename in [('asc-mission-planner', planner, 'planner/__init__.py'),
                                    ('aps-app', aps_app, 'aps_app/__init__.py')]:
        try:
            installed = Path(metadata.distribution(name).locate_file(filename)).resolve()
        except metadata.PackageNotFoundError:
            installed = None
        if installed != Path(module.__file__).resolve():
            raise PlannerError('ENVIRONMENT_NOT_INSTALLED', 'offline-process требует установленных planner и aps-app wheels')
    attempt = directory / 'attempts' / str(job['fencing_token'])
    inputs, work = attempt / 'input', attempt / 'work'
    prepare_bundle(store, jobs, job, inputs, control=control)
    environment = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'TZ', 'MISSION_PLANNER_SOAP_ROOT',
                                                   'APS_SCRIPT_EXECUTOR')
                   if key in os.environ}
    environment.update(MISSION_PLANNER_JOB_MARKER=marker,
        MISSION_PLANNER_EXPECTED_PACKAGE_ROOT=str(aps_app.PACKAGE_ROOT),
        APS_EXPECTED_PLANNER_ROOT=str(Path(planner.__file__).resolve().parent),
        MISSION_PLANNER_PROCESS_CPUS=str(int(limits['cpu_count'])),
        HOME=str(work), TMPDIR=str(attempt / 'tmp'), MPLCONFIGDIR=str(work / 'matplotlib'),
        CUDA_VISIBLE_DEVICES='')
    (attempt / 'tmp').mkdir()
    environment.update({key: str(requirements.get('blas_threads', int(limits['cpu_count']))) for key in
        ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS', 'CMAKE_BUILD_PARALLEL_LEVEL')})
    command = [sys.executable, '-I', '-m', 'aps_app.jobs.offline_process', '--input', str(inputs), '--work', str(work)]
    return command, environment, inputs, work


def control_process(work, action):
    # The executor creates its workspace exclusively. Avoid creating it before startup.
    if work.is_dir() and action in {'pause', 'cancel'}:
        atomic_json(work / 'control.json', {'action': action})


def copy_evidence(work, directory):
    """Only small known JSON files, after the process tree is stopped."""
    for name in ('runtime-environment.json', 'simulator-calls.json', 'metrics.json',
                 'retained-output-artifacts.json', 'progress.json', 'error.json'):
        if (work / 'run' / name).exists():
            atomic_json(directory / name, read_json(work, 'run/' + name, max_bytes=1024**2))


if __name__ == '__main__':
    from aps_app.jobs.job_entrypoint import apply_cpu_allocation, verify_package_root
    verify_package_root()
    apply_cpu_allocation(int(os.environ['MISSION_PLANNER_PROCESS_CPUS']))
    from aps_app.jobs.offline_executor import main
    main()
