"""Trusted publication boundary after the launcher has stopped the job executor."""

from pathlib import Path

from aps_app.jobs.bundle import input_references, read_json, regular_path, release_input_copies, verify_bundle
from aps_app.jobs.environment import environment_digest
from aps_app.jobs.invocation import job_subject
from aps_app.jobs.job_publication import reconcile_completion, request_identity
from aps_app.jobs.output_merge import merge_job_outputs
from planner.domain import MissionProject, RunManifest
from planner.domain.jobs import artifact_references
from planner.domain.publications import validate_publications
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, atomic_write_chunks, digest, file_digest


def _reject(message):
    raise PlannerError('JOB_OUTPUT_INVALID', message)


def collect_bundle(store, jobs, job, input_root, work_root, *, executor_stopped=False, release_inputs=False):
    """Validate the request, generation, schemas and bytes before an atomic MSB commit.

    executor_stopped is supplied by the trusted launcher after stopping the entire
    process tree/container. No receipt written by the child can assert this fact.
    """
    if executor_stopped is not True:
        raise PlannerError('JOB_EXECUTOR_RUNNING', 'Публикация возможна только после остановки исполнителя')
    jobs.queue.check_claim(job['id'], job['token'], generation=job['fencing_token'])
    request = jobs.read_request(job)
    if reconcile_completion(store, jobs, job, request=request):
        if release_inputs:
            release_input_copies(store, request, input_root, work_root)
        return {'state': 'COMPLETE', 'reconciled': True}
    bundled, bundle, snapshot = verify_bundle(input_root)
    if bundled != request or bundle['fencing_token'] != job['fencing_token']:
        _reject('Входы относятся к другому запросу или попытке')
    work_root = Path(work_root)
    receipt = read_json(work_root, 'output.json', max_bytes=4 * 1024**2)
    if (receipt.get('format_id') != 'aps-job-output-1.0'
            or any(receipt.get(key) != bundle[key] for key in
                   ('job_id', 'project_id', 'fencing_token', 'request_sha256'))
            or receipt.get('state') not in {'COMPLETE', 'FAILED', 'PAUSED', 'CANCELLED'}):
        _reject('Ответ исполнителя не соответствует заявке')
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    if receipt['state'] != 'COMPLETE':
        with jobs.publication_guard(job['id'], job['token'], generation=job['fencing_token']):
            atomic_json(directory / 'offline-output.json', receipt)
            if (work_root / 'run/error.json').exists():
                atomic_json(directory / 'error.json', read_json(work_root, 'run/error.json', max_bytes=1024**2))
        jobs.update(job['id'], job['token'], status=receipt['state'],
                    error=receipt.get('error', {}).get('message'))
        return receipt
    for name, field in [('output-project.json', 'project_sha256'), ('manifest.json', 'manifest_sha256')]:
        if file_digest(regular_path(work_root, 'run/' + name)) != receipt.get(field):
            _reject('Изменён файл результата исполнителя')
    project_data = read_json(work_root, 'run/output-project.json')
    manifest_data = read_json(work_root, 'run/manifest.json')
    # MSB restores and validates registered schemas; it does not run the operation.
    source, initial = MissionProject.from_dict(project_data), MissionProject.from_dict(snapshot)
    manifest = RunManifest.from_dict(manifest_data)
    if source.to_dict() != project_data or manifest.to_dict() != manifest_data:
        _reject('Неканоническая схема результата')
    expected = {'execution_kind': request['execution_kind'], 'job_request': request_identity(request),
        'fencing_token': job['fencing_token'], 'result_name': receipt.get('result_name'),
        'resource_allocation': job.get('resource_allocation')}
    expected.update({key: request.get('provenance', {}).get(key) for key in ('environment', 'experiment_revision')})
    if (source.name != job['project_id'] or manifest.name != job['id'] or manifest.state != 'COMPLETE'
            or manifest.project_fingerprint != request['project_fingerprint']
            or manifest.scenario_hash != digest(job_subject(initial, request['object_name']).to_dict())
            or manifest.pipeline != {'operation': request['operation'], 'obj': request['object_name'], **request['attributes']}
            or any(manifest.provenance.get(key) != value for key, value in expected.items())
            or environment_digest(manifest.versions, manifest.provenance.get('executor')) != request['engine_digest']):
        _reject('RunManifest не соответствует закреплённому запросу')
    validate_publications(source, previous=initial)
    initial_names = {item.name for item in initial.get_items()}
    items = {item.name: item for item in source.get_items()}
    if job['id'] in items:
        _reject('Исполнитель не должен создавать RunManifest вместо координатора')
    outputs = {name: item for name, item in items.items() if name not in initial_names}
    result_name = receipt.get('result_name')
    if result_name is not None:
        if result_name not in items:
            _reject('Отсутствует заявленный результат')
        outputs[result_name] = items[result_name]
    expected_outputs = {name: item.fingerprint() for name, item in outputs.items()}
    claimed = manifest.provenance.get('outputs', [])
    if (len(claimed) != len(expected_outputs)
            or {item['name']: item['fingerprint'] for item in claimed} != expected_outputs):
        _reject('Состав выходов отличается от RunManifest')
    journal = [ref for ref in manifest.artifacts if ref.role == 'msb-journal']
    if len(journal) != 1 or journal[0].sha256 != manifest.journal_sha256:
        _reject('Отсутствует согласованный MSB journal')
    references = artifact_references([project_data, manifest_data])
    if [ref.to_dict() for ref in references] != receipt.get('artifacts'):
        _reject('Изменён список выходных артефактов')
    def private_path(reference):
        path = regular_path(work_root, f'data/projects/{job["project_id"]}/{reference.relative_path}')
        if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
            _reject('Изменены байты выходного артефакта')
        return path
    # Check every returned reference, but publish bytes only for actual outputs.
    for reference in references:
        private_path(reference)
    descriptor = jobs.catalogue.resolve(request['operation'], request['attributes'])
    if descriptor.capabilities.get('collector_validation'):
        from types import SimpleNamespace

        from planner.storage.payloads import hydrate
        if digest(descriptor.describe()) != request['operation_contract']['descriptor_sha256']:
            _reject('Контракт collector не совпадает с закреплённым запросом')
        if not result_name or set(outputs) != {result_name}:
            _reject('Операция объявляет ровно один результат с именованными артефактами')
        class Reader:
            def read_artifact(self, project_id, reference):
                if project_id != job['project_id'] or reference.size_bytes > 16 * 1024**2:
                    _reject('Metadata для проверки collector превышают предел')
                return private_path(reference).read_bytes()
        reader = Reader()
        context = SimpleNamespace(project=initial, artifact_store=reader,
            materialize=lambda entity: hydrate(entity, reader, job['project_id']))
        descriptor.validate_result(outputs[result_name], job_subject(initial, request['object_name']),
            {key: value for key, value in request['attributes'].items() if key != 'compute_budget'}, context=context)
    retained = artifact_references([manifest_data, *[item.to_dict() for item in outputs.values()]])
    inputs = {(ref.relative_path, ref.sha256, ref.size_bytes) for ref in input_references(request)}
    for reference in retained:
        if (reference.relative_path, reference.sha256, reference.size_bytes) in inputs:
            store.artifact_path(job['project_id'], reference)
        else:
            store.put_artifact_file(job['project_id'], private_path(reference),
                role=reference.role, media_type=reference.media_type, expected_reference=reference)

    def merge(current):
        merge_job_outputs(current, source, manifest, initial_names=initial_names,
            revision_job=request.get('provenance', {}).get('experiment_revision') is not None,
            result_name=result_name)

    with store.lock(job['project_id']), jobs.publication_guard(job['id'], job['token'], generation=job['fencing_token']):
        # Keep the public replay entry point identical for connected and offline jobs.
        # Writing before the project commit also covers a lost acknowledgement.
        with store.artifact_path(job['project_id'], journal[0]).open('rb') as stream:
            atomic_write_chunks(directory/'journal.json', iter(lambda: stream.read(1024**2), b''))
        with regular_path(work_root, 'run/output-project.json').open('rb') as stream:
            atomic_write_chunks(directory/'output-project.json', iter(lambda: stream.read(1024**2), b''))
        # The verified output packet belongs beside the snapshot before the MSB commit.
        # A restart may have to rebuild manifest.json from the committed project.
        atomic_json(directory / 'offline-output.json', receipt)
        store.mutate(job['project_id'], merge)
        atomic_json(directory / 'manifest.json', manifest.to_dict())
    jobs.acknowledge_publication(job['id'], job['token'], result_name=result_name)
    if release_inputs:
        release_input_copies(store, request, input_root, work_root)
    return receipt
