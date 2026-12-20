"""One MSB invocation boundary shared by connected and offline executors."""

from datetime import UTC, datetime

from msb_arch.errors import HandlerError
from planner import MissionPlanner
from planner.errors import PlannerError, error_code
from planner.domain.content import digest


def utc_now():
    return datetime.now(UTC).isoformat()


def job_subject(project, object_name):
    return project if object_name == '' else project.get_item(object_name)


def operation_contract(descriptor):
    """Pin the same provider and schema at submission and execution."""
    return {'id': descriptor.id, 'schema_id': descriptor.schema_id, 'contract_version': descriptor.contract_version,
            'provider_id': descriptor.provider_id, 'provider_version': descriptor.provider_version,
            'descriptor_sha256': digest(descriptor.describe())}


def job_failure(error, stage):
    """Never copy raw Python exceptions into a public queue record."""
    if isinstance(error, PlannerError):
        return error
    code, message = {
        'prepare': ('1891_JOB_PREPARATION_FAILED', 'Не удалось подготовить задание'),
        'execute': ('1890_JOB_EXECUTION_FAILED', 'Прерван расчёт или публикация результата'),
        'supervise': ('1895_JOB_SUPERVISION_FAILED', 'Прервано наблюдение за исполнителем'),
        'recover': ('1893_JOB_RECOVERY_FAILED', 'Не удалось сверить состояние контейнера'),
    }[stage]
    source = getattr(error, 'code', None)
    if isinstance(error, HandlerError):
        # MSB preserves the original number in the text, without the exception object.
        prefix, separator, _ = str(error).partition(': ')
        if separator and error_code(prefix) == prefix:
            source = prefix
    if isinstance(source, str) and source:
        code = source
    return PlannerError(code, message + '. Проверьте журнал задания.')


CONTROL_TIMEOUT = '1889_JOB_CONTROL_TIMEOUT: Исполнитель остановлен принудительно после периода сохранения состояния'


class JobInterrupted(BaseException):
    def __init__(self, state):
        self.state = state


class ControlInterceptor:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self, request, call_next):
        self.callback()
        return call_next(request)


def job_planner(cleanup, project, store, directory, request, control, *, restricted, plugins=None, job_reader=None):
    """Give tasks and installed engines the same job controls and MSB journal."""
    from aps_app.jobs.execution.publication import ExternalEffectBoundary

    planner = MissionPlanner(project, plugins=plugins, artifact_store=store, run_directory=directory,
        model_inputs=request.get('provenance', {}).get('model_inputs'), job_reader=job_reader,
        journal_path=directory / 'journal.json', control=control, progress=control.progress)
    cleanup.callback(planner.close)
    planner.add_interceptor(ControlInterceptor(control))
    planner.add_interceptor(ExternalEffectBoundary(planner.operation_catalogue, directory, restricted=restricted))
    return planner


def invoke_request(planner, request):
    """Validate the pinned input and contract, then let MSB dispatch exactly once."""
    if planner.project.fingerprint() != request['project_fingerprint']:
        raise PlannerError('JOB_INPUT_CHANGED', 'Закреплённые входы задания изменились')
    subject = job_subject(planner.project, request['object_name'])
    descriptor = planner.operation_catalogue.resolve(request['operation'], request['attributes'])
    fixed = request.get('operation_contract')
    if fixed is not None and fixed != operation_contract(descriptor):
        raise PlannerError('OPERATION_VERSION_UNSUPPORTED', 'Контракт провайдера изменился после enqueue')
    normalized = planner.validate_request(request['operation'], subject, request['attributes'],
                                         contract_version=fixed['contract_version'] if fixed else None)
    declared = descriptor.execution_requirements(subject, normalized, context=planner)
    if any(request.get('execution_requirements', {}).get(key) != value for key, value in declared.items()):
        raise PlannerError('EXECUTION_REQUIREMENTS_CHANGED', 'Требования операции изменились после постановки в очередь')
    attributes = {key: value for key, value in normalized.items() if key != 'compute_budget'}
    return getattr(planner, request['operation'])(subject, **attributes)
