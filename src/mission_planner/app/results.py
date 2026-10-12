"""Сохранение любого результата MSB по содержимому, независимо от прибора."""

from mission_planner.storage.local_project_store import digest


def keep_result(planner, entity, *, namespace):
    """Вынести большие поля и сохранить одну версию идентичного результата."""
    if planner.artifact_store is not None:
        from mission_planner.storage.payloads import externalize
        entity = externalize(entity, planner.artifact_store, planner.project.name,
                             threshold_bytes=planner.payload_threshold_bytes)
    data = entity.to_dict()
    data.pop('name', None)
    entity.name = f'{namespace}-{digest(data)[:20]}'
    if entity.name not in {item.name for item in planner.project.get_items()}:
        planner.project.add_item(entity)
    return planner.project.get_item(entity.name)
