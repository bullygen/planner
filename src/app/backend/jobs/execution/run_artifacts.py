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
        # A calendar replay can carry journals from earlier jobs among its inputs.
        # Only the journal written here describes the current dispatch.
        from planner.storage.local_project_store import artifact_reference
        manifest.artifacts = [
            artifact_reference(item.sha256, item.size_bytes, role='input-msb-journal', media_type=item.media_type)
            if item.role == 'msb-journal' else item for item in manifest.artifacts
        ] + [reference]
    from planner.domain import Entity
    items = {item.name: item for item in outputs}
    # Повторный запрос может вернуть уже существующий immutable результат.
    if isinstance(result, Entity):
        items[result.name] = result
    manifest.provenance = {**manifest.provenance, 'outputs': [
        {'name': item.name, 'fingerprint': item.fingerprint()} for item in items.values()]}
    # The supervisor must not materialize a large output project to measure its
    # retained artifacts. Record compact references while the child owns it.
    references = {}
    def visit(value):
        if isinstance(value, dict):
            if value.get('type') == 'ArtifactRef':
                references[value['sha256']] = value['size_bytes']
            else:
                for child in value.values():
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    for item in items.values():
        visit(item.to_dict())
    from planner.storage.local_project_store import atomic_json
    atomic_json(directory / 'retained-output-artifacts.json', references)
