"""Файловые проекты, атомарные артефакты и проверка целостности."""

from planner.storage.local_project_store import ProjectStore, atomic_json, digest

__all__ = ["ProjectStore", "atomic_json", "digest", "read_item"]


def read_item(store, project_id, name, *, materialize=False):
    """Read a saved item. Verify publications and load referenced data on demand."""
    project = store.open(project_id)
    item = project.get_item(name)
    if not materialize:
        return item
    from planner.domain.jobs.publications import validate_publications
    from planner.storage.payloads import hydrate
    validate_publications(project)
    return hydrate(item, store, project_id)
