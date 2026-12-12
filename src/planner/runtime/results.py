"""Сохранение любого результата MSB по содержимому, независимо от прибора."""

from contextlib import nullcontext
from contextvars import ContextVar

from msb_arch import BaseEntity

from planner.errors import PlannerError
from planner.domain.content import digest
from planner.domain.jobs.publications import record_publication, revise_workflow, validate_publications

publication_contract = ContextVar('planner_publication_contract', default=None)


def validate_publication(planner, result):
    """Check a result before storage when the current MSB operation owns publication."""
    active = publication_contract.get()
    if active is not None and active[0] is planner:
        _, descriptor, source, attributes, _ = active
        descriptor.validate_publication(result, source, attributes, context=planner)


def _published(planner, result, fingerprint):
    """Remember an already validated logical result's stored identity for this request only."""
    if hasattr(planner, '_publication_baseline'):
        planner._publication_baseline[result.name] = fingerprint
    active = publication_contract.get()
    if active is not None and active[0] is planner:
        active[4][result.name] = result.fingerprint()
    return result


def matching_fingerprint(project, output):
    """Use a project reference only if the stored and returned values agree."""
    saved = project.get_all().get(output.name)
    if saved is not None:
        fingerprint = saved.fingerprint()
        if saved is output or fingerprint == output.fingerprint():
            return fingerprint


def keep_result(planner, entity, *, namespace):
    """Вынести большие поля и сохранить одну версию идентичного результата."""
    from planner.storage.payloads import staged_externalize
    if not isinstance(entity, BaseEntity):
        raise PlannerError('OPERATION_RESULT_INVALID', 'Публикация требует сохраняемый объект MSB')
    validate_publications(planner.project)
    # Publishing a version of an existing object must not rename its source.
    if planner.project.get_all().get(entity.name) is entity:
        entity = entity.clone()
    stage = (staged_externalize(entity, planner.artifact_store, planner.project.name,
                               threshold_bytes=planner.payload_threshold_bytes)
             if planner.artifact_store is not None else nullcontext((entity, lambda: None)))
    with stage as (stored, publish):
        data = stored.to_dict()
        data.pop('name', None)
        stored.name = f'{namespace}-{digest(data)[:20]}'
        entity.name = stored.name
        fingerprint = entity.fingerprint()
        validate_publication(planner, entity)
        if entity.fingerprint() != fingerprint:
            raise PlannerError('OPERATION_RESULT_CHANGED', 'Проверяющий код изменил результат')
        existing = planner.project.get_all().get(stored.name)
        if existing is not None and existing.to_dict() != stored.to_dict():
            raise PlannerError('RESULT_COLLISION', 'Опубликованное имя занято другим содержимым')
        publish()
        if existing is None:
            planner.project.add_item(stored)
        result = planner.project.get_item(stored.name)
        return _published(planner, result, record_publication(planner.project, result))


def publish_named(planner, entity, *, workflow_revision=False):
    """Publish an explicitly named input version after its ordinary MSB operation validates it."""
    validate_publications(planner.project, expected=planner._publication_baseline)
    if entity.name == 'metadata':
        raise PlannerError('CONFIG_NAME_EXISTS', 'Имя metadata зарезервировано метаданными проекта')
    validate_publication(planner, entity)
    if workflow_revision:
        fingerprint = revise_workflow(planner.project, entity)
    else:
        planner.project.add_item(entity)
        fingerprint = record_publication(planner.project, planner.project.get_item(entity.name))
    return _published(planner, planner.project.get_item(entity.name), fingerprint)
