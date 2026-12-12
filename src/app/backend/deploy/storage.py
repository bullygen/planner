"""Offline transition to the local portable store. Moves on the same filesystem."""
import json
import os
from pathlib import Path
import sqlite3
import uuid

from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json


def move(source, target):
    if not source.exists():
        return
    if source.is_symlink() or target.exists() or target.is_symlink():
        raise PlannerError('STORAGE_CONFLICT', 'Нужен свободный путь назначения', source=str(source), target=str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)


def rebind_installed_tables(source, destination):
    """Retarget existing connector data links owned by this migrated installation."""
    runtime = Path(os.environ.get('MISSION_PLANNER_SOAP_ROOT', 'external/spacecraft/soap_runtime')).resolve()
    old = source/'system/simulators/soap'
    current = destination/'projects/model-inputs/models/soap'
    if not (current/'Files').is_dir():
        return
    for directory in (runtime/'source', runtime/'previous/source'):
        link = directory/'Files'
        if link.is_symlink() and link.resolve() == old/'Files':
            pending = directory/('.aps-files-' + uuid.uuid4().hex)
            try:
                pending.symlink_to(current/'Files', target_is_directory=True)
                pending.replace(link)
            finally:
                pending.unlink(missing_ok=True)
    layout = runtime/'layout.json'
    if layout.is_file():
        value = json.loads(layout.read_bytes())
        if value.get('data_root') == str(old):
            atomic_json(layout, {**value, 'data_root': str(current)})


def migrate(source, destination):
    """Call with local API, IDE and workers stopped. Repeat after interruption."""
    from sqlalchemy import select, update
    from aps_app.adapters.auth.auth import AuthStore
    from aps_app.db.database import Database
    from aps_app.db.schema import auth_control, installation_settings, workspaces
    from aps_app.projects.git_storage import git_path

    source, destination = Path(source).resolve(), Path(destination).resolve()
    if os.environ.get('APS_DATABASE_URL'):
        raise PlannerError('STORAGE_CONFIG_INVALID', 'Команда переносит локальную SQLite. Уберите APS_DATABASE_URL.')
    if source != destination:
        if source.is_relative_to(destination) or destination.is_relative_to(source):
            raise PlannerError('STORAGE_CONFLICT', 'Корни хранилищ не должны быть вложены')
        if source.exists():
            if not ((source/'projects').is_dir() or (source/'system').is_dir()):
                raise PlannerError('STORAGE_NOT_FOUND', 'В исходном каталоге нет данных APS')
            if destination.exists():
                raise PlannerError('STORAGE_CONFLICT', 'Каталог назначения уже существует')
        elif not destination.is_dir():
            raise PlannerError('STORAGE_NOT_FOUND', 'Исходное хранилище не найдено')
    root = source if source.exists() else destination
    if not root.is_dir():
        raise PlannerError('STORAGE_NOT_FOUND', 'Хранилище не найдено')
    if not ((root/'projects').is_dir() or (root/'system').is_dir()):
        raise PlannerError('STORAGE_NOT_FOUND', 'Нет каталога проектов или прежних данных APS')
    legacy = root/'system'
    if (legacy/'auth.sqlite').exists():
        raise PlannerError('AUTH_MIGRATION_REQUIRED', 'Сначала проверьте перенос auth.sqlite и уберите её вместе с резервной копией в защищённое место')
    history = legacy/'simulators/soap/history'
    if history.is_dir() and any(history.iterdir()):
        raise PlannerError('STORAGE_OWNER_REQUIRED', 'Сначала разберите прежнюю историю SOAP по проектам')
    old_db = legacy/'jobs.sqlite'
    if old_db.exists():
        if (root/'aps.sqlite').exists():
            raise PlannerError('STORAGE_CONFLICT', 'Найдены две базы APS')
        with sqlite3.connect(old_db, timeout=1) as connection:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                if connection.execute("SELECT 1 FROM jobs WHERE status='RUNNING' LIMIT 1").fetchone():
                    raise PlannerError('STORAGE_BUSY', 'В очереди есть исполняющееся задание')
            if connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                raise PlannerError('STORAGE_BUSY', 'Остановите службы APS перед переносом')
        connection.close()
    if root != destination:
        move(root, destination)
    legacy = destination/'system'
    old_db = legacy/'jobs.sqlite'
    if old_db.exists():
        move(old_db, destination/'aps.sqlite')
    store = ProjectStore(destination)
    model_files = [(legacy/'simulators/soap/Files', 'soap/Files'), (legacy/'science/ariadna', 'ariadna')]
    if any(src.exists() for src, _ in model_files):
        if not (store.project_path('model-inputs')/'project.json').is_file():
            store.create('model-inputs', title='Исходные таблицы SOAP и ARIADNA')
        for src, rel in model_files:
            move(src, store.project_path('model-inputs')/'models'/rel)

    db = Database.for_root(destination)
    try:
        AuthStore(destination, database=db)
        with db.transaction(write=True) as connection:
            work = list(connection.execute(select(workspaces.c.project_id, workspaces.c.id)))
            policy = legacy/'resource-policy.json'
            if policy.is_file():
                from aps_app.jobs.queue.resource_policy import _status
                encoded = policy.read_text()
                _status(destination, encoded)
                row = installation_settings.c.name == 'resource-policy'
                previous = connection.scalar(select(installation_settings.c.value).where(row))
                if previous is not None and json.loads(previous) != json.loads(encoded):
                    raise PlannerError('STORAGE_CONFLICT', 'Настройки ресурсов в базе и файле различаются')
                connection.execute(update(installation_settings).where(row).values(value=encoded))
            local_key = connection.scalar(select(auth_control.c.local_key).where(auth_control.c.id == 1))
        if policy.exists():
            policy.unlink()
        keyfile = legacy/'session.key'
        if keyfile.is_file() and local_key is not None and keyfile.read_bytes() == local_key:
            keyfile.unlink()
        docs = destination/'services/docs'
        for item in docs.glob('*.git'):
            if not (store.project_path(item.stem)/'project.json').is_file():
                raise PlannerError('STORAGE_OWNER_REQUIRED', 'Не найден проект книги Git', project=item.stem)
            git_path(store, item.stem, 'docs.git', item)
        for project, workspace in work:
            git_path(store, project, 'workspaces/'+workspace+'.git', destination/'services/workspaces'/(workspace+'.git'))
    finally:
        db.close()
    # The connector used to create this ignore file alongside Files and history.
    ignored = legacy/'simulators/soap/.gitignore'
    if ignored.is_file() and ignored.read_text().startswith('# Generated locally by the connector.'):
        ignored.unlink()
    for name in ('.session-key.lock', 'resource-policy.lock'):
        (legacy/name).unlink(missing_ok=True)
    for name in ('system/simulators/soap/history','system/simulators/soap','system/simulators','system/science',
                 'services/workspaces','services/docs','services','system'):
        directory=destination/name
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    rebind_installed_tables(source, destination)
    return {'root': str(destination), 'projects': sorted(p.name for p in store.projects.iterdir() if p.is_dir()),
            'other_entries': sorted(p.name for p in destination.iterdir() if p.name not in {'projects','aps.sqlite'})}
