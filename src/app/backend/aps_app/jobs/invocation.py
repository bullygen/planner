"""One MSB invocation boundary shared by connected and offline executors."""

from datetime import UTC, datetime

from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def utc_now():
    return datetime.now(UTC).isoformat()


def job_subject(project, object_name):
    return project if object_name == '' else project.get_item(object_name)


class JobInterrupted(BaseException):
    def __init__(self, state):
        self.state = state


class ControlInterceptor:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self, request, call_next):
        self.callback()
        return call_next(request)


def invoke_request(planner, request):
    """Validate the pinned input and contract, then let MSB dispatch exactly once."""
    if planner.project.fingerprint() != request['project_fingerprint']:
        raise PlannerError('JOB_INPUT_CHANGED', 'Закреплённые входы задания изменились')
    subject = job_subject(planner.project, request['object_name'])
    descriptor = planner.operation_catalogue.resolve(request['operation'], request['attributes'])
    fixed = request.get('operation_contract')
    if fixed is not None and fixed != {'id': descriptor.id, 'schema_id': descriptor.schema_id,
            'contract_version': descriptor.contract_version, 'provider_id': descriptor.provider_id,
            'provider_version': descriptor.provider_version, 'descriptor_sha256': digest(descriptor.describe())}:
        raise PlannerError('OPERATION_VERSION_UNSUPPORTED', 'Контракт провайдера изменился после enqueue')
    normalized = planner.validate_request(request['operation'], subject, request['attributes'],
                                         contract_version=fixed['contract_version'] if fixed else None)
    declared = descriptor.execution_requirements(subject, normalized, context=planner)
    if any(request.get('execution_requirements', {}).get(key) != value for key, value in declared.items()):
        raise PlannerError('EXECUTION_REQUIREMENTS_CHANGED', 'Требования операции изменились после постановки в очередь')
    attributes = {key: value for key, value in normalized.items() if key != 'compute_budget'}
    return getattr(planner, request['operation'])(subject, **attributes)
