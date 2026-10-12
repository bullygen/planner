"""Общие ссылки на происхождение результатов job; без зависимости от сценария."""

def publish_run_evidence(store, project_id, directory, manifest, outputs, *, result=None):
    """Закрепить завершённый MSB journal и идентичности результатов перед commit.

    Журнал уже завершён обработчиком MSB, поэтому не содержит ссылки на себя.
    Сам RunManifest сохраняется контроллером после добавления этих метаданных.
    """
    journal = directory / 'journal.json'
    if journal.is_file():
        reference = store.put_artifact_file(project_id, journal, role='msb-journal', media_type='application/json')
        manifest.journal_sha256 = reference.sha256
        manifest.artifacts = [*manifest.artifacts, reference]
    from mission_planner.domain import Entity
    items = {item.name: item for item in outputs}
    # Повторный запрос может вернуть уже существующий immutable результат.
    if isinstance(result, Entity):
        items[result.name] = result
    manifest.provenance = {**manifest.provenance, 'outputs': [
        {'name': item.name, 'fingerprint': item.fingerprint()} for item in items.values()]}
