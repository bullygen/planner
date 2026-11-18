"""Read portable execution receipts without opening or constructing a server queue."""

import json
import re

from planner.errors import PlannerError
from planner.storage.local_project_store import digest, safe_path


def completed_job(store, project_id, job_id):
    """A receipt describes a finished process, never the state of an active worker."""
    if store is None:
        raise PlannerError('RUN_CONTEXT_REQUIRED', 'Для чтения результата нужен ProjectStore')
    if not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{32}', job_id):
        raise PlannerError('JOB_NOT_FOUND', 'Некорректный идентификатор задания')
    directory = safe_path(store.project_path(project_id) / 'runs', job_id)
    if not (directory / 'request.json').is_file():
        raise PlannerError('JOB_NOT_FOUND', 'Задание отсутствует в выбранном проекте')
    if not (directory / 'execution-receipt.json').is_file():
        raise PlannerError('EXPERIMENT_RUN_PENDING', 'Нет подтверждения завершения процесса; состояние очереди требует приложения')
    receipt = json.loads((directory / 'execution-receipt.json').read_text())
    checksum = receipt.pop('receipt_hash', None)
    if checksum != digest(receipt) or receipt.get('job_id') != job_id or not receipt.get('process_finished'):
        raise PlannerError('EXPERIMENT_RECEIPT_CHANGED', 'Некорректный ресурсный receipt')
    request = json.loads((directory / 'request.json').read_text())
    if request.get('project_id') != project_id or request.get('job_id') != job_id:
        raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Запуск относится к другому проекту')
    manifest_path = directory / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    error_path = directory / 'error.json'
    error = json.loads(error_path.read_text()).get('error') if error_path.is_file() else None
    return {'id': job_id, 'project_id': project_id, 'status': receipt['job_status'],
            'result_name': receipt.get('result_name', manifest.get('provenance', {}).get('result_name')),
            'error': receipt.get('error', error)}
