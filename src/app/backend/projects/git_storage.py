"""Place both project Git stores next to their MSB objects and migrate older roots."""
from planner.errors import PlannerError
from planner.storage.local_project_store import safe_path


def git_path(store, project, name, legacy):
    root = store.project_path(project)
    path = safe_path(root, '.aps/git/' + name)
    if not legacy.exists():
        return path
    with store.lock(project):
        if legacy.exists():
            if path.exists() or legacy.is_symlink():
                raise PlannerError('STORAGE_CONFLICT', 'Проверьте два расположения Git проекта перед переносом')
            path.parent.mkdir(parents=True, exist_ok=True)
            legacy.rename(path)
    return path
