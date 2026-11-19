"""Reconcile the atomic project publication with the separate durable queue index."""

from planner.domain import RunManifest
from planner.domain.jobs import artifact_references
from planner.domain.publications import validate_publications
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest


def request_identity(request):
    return {'request_sha256': digest(request), 'idempotency_key': request.get('idempotency_key')}


def reconcile_completion(store, jobs, job, *, request=None):
    """A committed manifest is the completion receipt, even if the child lost its DB update.

    Validate published outputs and artifacts before returning success. This reads
    saved MSB objects only; it never invokes engines or reconstructs a result.
    """
    current = store.open(job['project_id'])
    index = validate_publications(current)
    if job['id'] not in index:
        return False
    manifest = current.get_item(job['id'])
    request = jobs.read_request(job) if request is None else request
    if (not isinstance(manifest, RunManifest) or manifest.state != 'COMPLETE'
            or manifest.project_fingerprint != job['fingerprint']
            or manifest.provenance.get('job_request') != request_identity(request)):
        raise PlannerError('JOB_PUBLICATION_CONFLICT', 'Публикация не принадлежит этому запросу')
    items = {item.name: item for item in current.get_items()}
    for output in manifest.provenance.get('outputs', ()):
        item = items.get(output['name'])
        if item is None or item.fingerprint() != output['fingerprint']:
            raise PlannerError('JOB_PUBLICATION_CONFLICT', 'Опубликованный результат задания изменился')
        for reference in artifact_references(item.to_dict()):
            store.artifact_path(job['project_id'], reference)
    for reference in artifact_references(manifest.to_dict()):
        store.artifact_path(job['project_id'], reference)
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    atomic_json(directory / 'manifest.json', manifest.to_dict())
    jobs.acknowledge_publication(job['id'], job['token'], result_name=manifest.provenance.get('result_name'))
    return True


def require_retry_safe(directory):
    """An uncertain external side effect requires reconciliation by its operator."""
    if (directory / 'external-effect.json').exists():
        raise PlannerError('JOB_RETRY_UNSAFE',
            'Предыдущая попытка могла выполнить внешнее действие; проверьте его исход перед новой подачей')


class ExternalEffectBoundary:
    """Record even nested external MSB operations before they reach a driver."""

    def __init__(self, catalogue, directory, *, restricted=False):
        self.catalogue, self.directory, self.restricted = catalogue, directory, restricted

    def __call__(self, request, call_next):
        descriptor = self.catalogue.resolve(request['operation'], request.get('attributes') or {})
        if self.restricted and (descriptor.side_effect_class == 'external' or 'admin' in descriptor.permissions):
            raise PlannerError('PROJECT_FORBIDDEN', 'Вложенная операция требует отдельного разрешения')
        if descriptor.side_effect_class == 'external':
            atomic_json(self.directory / 'external-effect.json', {
                'operation_id': descriptor.id, 'contract_version': descriptor.contract_version})
        return call_next(request)
