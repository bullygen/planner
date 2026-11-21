"""Final resource evidence written by the supervisor after the job process exits.

The receipt is separate from the child's RunManifest: the child cannot certify
its own final process lifetime. Measurements state their actual scope explicitly.
"""

import json
import os
import platform
import re
from pathlib import Path

from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest, file_digest


def validate_requirements(value):
    if not isinstance(value, dict) or set(value) - {'blas_threads', 'gpu_count', 'gpu_vram_bytes', 'disk_bytes', 'disk_policy', 'executor', 'environment_digest'}:
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Неизвестное требование к процессу')
    if any(type(number) is not int or number < 0 or (key in ('blas_threads', 'disk_bytes') and number == 0)
           for key, number in value.items() if key not in {'executor', 'disk_policy', 'environment_digest'}):
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Нужны целочисленные ресурсные пределы')
    if value.get('gpu_count', 0) == 0 and value.get('gpu_vram_bytes', 0) != 0:
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'VRAM требует GPU')
    if 'executor' in value and value['executor'] != 'podman':
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Неизвестное требование изоляции')
    if 'disk_policy' in value and (value['disk_policy'] not in {'monitored', 'hard'} or not value.get('disk_bytes')):
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Disk policy требует явный предел disk_bytes')
    if 'environment_digest' in value and (not isinstance(value['environment_digest'], str)
            or not re.fullmatch('[0-9a-f]{64}', value['environment_digest'])):
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Нужен digest вычислительного окружения')


def require_environment(requirements, manifest_digest):
    validate_requirements(requirements)
    if 'environment_digest' in requirements and requirements['environment_digest'] != manifest_digest:
        raise PlannerError('EXECUTION_ENVIRONMENT_MISMATCH', 'Объявленное окружение не совпадает с выбранным runtime')


def require_executor(request, executor):
    requirements = request.get('execution_requirements', {})
    validate_requirements(requirements)
    environment = (request.get('provenance') or {}).get('environment')
    require_environment(requirements, environment.get('manifest_digest') if isinstance(environment, dict) else None)
    if requirements.get('executor') == 'podman' and executor != 'podman':
        raise PlannerError('ISOLATED_EXECUTOR_REQUIRED', 'Запрос требует отдельного контейнерного задания')


def process_requirements(directory, limits):
    """Read only requirements frozen by the task hook in the submitted request."""
    value = json.loads((directory / 'request.json').read_text()).get('execution_requirements', {})
    admit_requirements(value, limits)
    return value


def admit_requirements(value, limits):
    validate_requirements(value)
    if value.get('blas_threads', limits['cpu_count']) > limits['cpu_count']:
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'BLAS threads превышает CPU allocation')
    # GPU resource admission/measurement is deliberately not inferred from a trainer role.
    if value.get('gpu_count', 0):
        raise PlannerError('GPU_ADMISSION_UNAVAILABLE', 'Для этого протокола ещё не настроен GPU admission/VRAM collector')


def write_environment(directory):
    """Actual child allocation, after job_entrypoint applied CPU affinity."""
    cpu_model = next((line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
                      if line.startswith('model name')), None)
    hardware = {'machine': platform.machine(), 'processor_model': cpu_model,
                'kernel': platform.release(), 'cpu_affinity': sorted(os.sched_getaffinity(0)),
                'blas_threads': {key: os.environ.get(key) for key in
                    ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')},
                'cuda_visible_devices': os.environ.get('CUDA_VISIBLE_DEVICES')}
    import planner
    atomic_json(directory / 'runtime-environment.json', hardware | {'hardware_identity': digest(hardware),
        'package_root': str(Path(planner.__file__).resolve().parent),
        'application_package_root': str(Path(__file__).resolve().parents[1])})


def _retained_files(root):
    """Bytes retained in this job directory; no claim about transient peak disk use."""
    return sum(path.stat().st_size for path in root.rglob('*') if path.is_file() and not path.is_symlink()
               and path.name != 'execution-receipt.json')


def publish_receipt(store, current, final, directory, usage, *, requirements):
    """Bind final supervisor usage to request, manifest and actual child environment."""
    environment_path = directory / 'runtime-environment.json'
    environment = json.loads(environment_path.read_text()) if environment_path.is_file() else None
    calls_path = directory / 'simulator-calls.json'
    calls = json.loads(calls_path.read_text())['count'] if calls_path.is_file() else None
    # CAS references are immutable; sum each output payload once, including reused
    # blobs. This is retained result size, not physical filesystem allocation.
    references_path = directory / 'retained-output-artifacts.json'
    references = json.loads(references_path.read_text()) if references_path.is_file() else {}
    source = directory / 'input-project.json'
    measured = {'wall_time_s': usage['wall_time_s'], 'cpu_time_s': usage['cpu_time_s'],
        'peak_rss_bytes': usage['peak_rss_bytes'], 'simulator_calls': calls,
        'peak_gpu_vram_bytes': 0 if environment and environment['cuda_visible_devices'] == '' else None,
        'disk_bytes': _retained_files(directory) + sum(references.values())}
    receipt = {'schema_version': 'execution-receipt-1.0', 'job_id': current['id'], 'job_status': final['status'],
        'preparation': {'wall_time_s': usage.get('preparation_wall_time_s'), 'cpu_time_s': None, 'peak_rss_bytes': None},
        'resource_allocation': current.get('resource_allocation'),
        'error': final.get('error'), 'result_name': final.get('result_name'),
        'request_sha256': file_digest(directory / 'request.json'),
        'input_project_sha256': file_digest(source), 'manifest_sha256': file_digest(directory / 'manifest.json')
            if (directory / 'manifest.json').is_file() else None,
        'process_finished': True, 'exit_code': usage.get('exit_code'), 'forced_stop': usage.get('forced_stop'),
        'resource_usage': measured, 'limits': usage['limits'], 'requirements': requirements, 'environment': environment,
        'accounting': {'cpu_rss': usage['accounting'], 'wall_time': 'supervisor_preparation_plus_worker_process_and_prior_attempts',
                      'preparation_cpu_rss': 'not_measured; wall time recorded separately',
                      'disk': 'retained_job_files_plus_unique_output_CAS_logical_bytes; not_peak_disk_allocation',
                      'gpu': 'CUDA disabled by supervisor' if measured['peak_gpu_vram_bytes'] == 0 else 'not_measured'}}
    receipt['receipt_hash'] = digest(receipt)
    atomic_json(directory / 'execution-receipt.json', receipt)
    return receipt
