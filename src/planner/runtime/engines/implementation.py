"""Describe the implementation of an engine without loading the registry or providers."""

import inspect
import marshal
from functools import lru_cache
from hashlib import sha256
from importlib import metadata
from pathlib import Path

from planner.domain import EngineSpec
from planner.domain.content import digest
from planner.errors import PlannerError
from planner.storage.local_project_store import file_digest


def _stamp(path):
    """ctime обнаруживает перезапись даже при восстановленном mtime."""
    state = path.stat()
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns


@lru_cache(maxsize=2048)
def _file_hash(path, stamp):
    """Хранить только digest; большой native/ephemeris файл читается потоком."""
    return file_digest(path)


def content_hash(path):
    """Повторное чтение нужно только после изменения файла; гонка запрещает cache hit."""
    path = Path(path).resolve()
    before = _stamp(path)
    value = _file_hash(path, before)
    if _stamp(path) != before:
        raise PlannerError("PROVENANCE_INPUT_CHANGED", "Файл изменился во время чтения версии", path=str(path))
    return value


def _function_identity(function):
    """Файл установленного модуля или код живой ячейки; JSON не загружает функции."""
    try:
        filename = Path(inspect.getfile(function))
    except (TypeError, OSError):
        filename = None
    if filename is not None and filename.is_file():
        return {'origin': 'file', 'module': function.__module__, 'function': function.__qualname__,
                'source': content_hash(filename)}
    code = getattr(function, '__code__', None)
    if code is None:
        raise PlannerError('MODULE_FUNCTION_INVALID', 'Нужна Python-функция с доступным файлом или кодом ячейки')
    return {'origin': 'notebook', 'function': function.__qualname__,
            'code': sha256(marshal.dumps(code)).hexdigest(), 'worker_installation_required': True}


def implementation_manifest(engine_class):
    """Сохранить код класса и его предков; пути отсчитываются от места объявления.

    Наследование не переносит файлы библиотеки в каталог пользовательского
    расширения. Дополнительные объявления не скрывают зависимости предков.
    Входной JSON проекта не определяет эти пути.
    """
    from planner.ports.tasks import ProjectTask
    if type(engine_class) is ProjectTask:
        engine_class = engine_class.function
        hierarchy = (engine_class, ProjectTask)
    else:
        hierarchy = engine_class.__mro__
    module = Path(inspect.getfile(engine_class)).resolve()
    owner = next((base for base in hierarchy if 'IMPLEMENTATION_FILES' in base.__dict__), None)
    paths, packages = {'module': module}, set()

    def add(name, path):
        if name in paths:
            raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Повтор имени зависимости в иерархии классов', dependency=name)
        paths[name] = path

    for base in hierarchy:
        if base is object:
            continue
        declared = base.__dict__.get('IMPLEMENTATION_FILES', {})
        required = base.__dict__.get('IMPLEMENTATION_PACKAGES', ())
        if (not isinstance(declared, dict) or any(not isinstance(key, str) or not key or key == 'module' for key in declared)
                or not isinstance(required, (tuple, list)) or any(not isinstance(name, str) or not name for name in required)):
            raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Нужны именованные IMPLEMENTATION_FILES и список IMPLEMENTATION_PACKAGES')
        packages.update(required)
        try:
            origin = module if base is engine_class else Path(inspect.getfile(base)).resolve()
        except TypeError:
            if declared:
                raise PlannerError('ENGINE_PROVENANCE_INVALID', 'У класса с зависимостями нет исходного файла') from None
            continue  # Встроенные типы Python учитываются версией среды.
        prefix = f'base:{base.__module__}.{base.__qualname__}:'
        if base is not engine_class and origin != module:
            add(prefix + 'module', origin)
        for key, value in declared.items():
            try:
                path = origin.parent / Path(value)
            except TypeError as error:
                raise PlannerError('ENGINE_PROVENANCE_INVALID', 'Зависимость должна задавать путь файла', dependency=key) from error
            add(key if base is owner else prefix + key, path)
    return {"files": {key: content_hash(path) for key, path in sorted(paths.items())},
            "packages": {name: metadata.version(name) for name in sorted(packages)}}


def engine_spec(engine_class, kind: str, plugin_id: str, *, domains=None, **capabilities) -> EngineSpec:
    """Зафиксировать код и версии; композиция может явно передать snapshot IDs."""
    if domains is None:
        domains = getattr(engine_class, "DOMAINS", ())
    if not domains:
        raise PlannerError("ENGINE_DOMAINS_REQUIRED", "Плагин должен явно объявить DOMAINS")
    return EngineSpec(name=plugin_id, kind=kind, plugin_id=plugin_id,
                      plugin_version=getattr(engine_class, "PLUGIN_VERSION", "0.1.0"),
                      implementation_digest=digest(implementation_manifest(engine_class)),
                      domains=list(domains),
                      capabilities={"deterministic_if_seeded": True, **capabilities})
