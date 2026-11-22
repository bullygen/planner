"""Локальный source of truth с SHA-256, блокировками и безопасными путями.

Project сериализуется самим MSB. Хранилище отвечает только за файловые операции,
атомарный commit, immutable blobs и переносимый bundle без системных секретов.
"""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import threading
import uuid
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any

from msb_arch import Manipulator

from planner.domain import ArtifactRef, MissionProject
from planner.errors import PlannerError


PROJECT_DIRECTORIES = ("configs", "blocks", "plans", "runs", "objects/sha256", "datasets", "models",
                       "exports", "tmp", "files", "trash")


def json_bytes(value: Any) -> bytes:
    """Канонический JSON без NaN для переносимого содержания и hash."""
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    """SHA-256 байтов либо канонического JSON; не зависит от Python hash seed."""
    hasher = hashlib.sha256()
    for chunk in (value,) if isinstance(value, bytes) else iter_json_bytes(value):
        hasher.update(chunk)
    return hasher.hexdigest()


def iter_json_bytes(value: Any):
    """Те же канонические байты порциями, без полного JSON str и его bytes-копии.

    Буфер ограничен 64 Ki символов плюс один JSON token. Самое длинное строковое
    поле всё ещё обрабатывается стандартным encoder целиком.
    """
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    buffer, size = [], 0
    for token in encoder.iterencode(value):
        buffer.append(token)
        size += len(token)
        if size >= 65536:
            yield "".join(buffer).encode()
            buffer, size = [], 0
    if buffer:
        yield "".join(buffer).encode()


def file_digest(path: Path) -> str:
    """Потоковый hash больших телеметрических файлов без загрузки в память."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def artifact_reference(sha256, size_bytes, *, role='data', media_type='application/json'):
    """Describe a content-addressed blob before publication, without creating a file."""
    return ArtifactRef(name=f'{role}-{sha256[:16]}', relative_path=f'objects/sha256/{sha256[:2]}/{sha256}',
                       sha256=sha256, size_bytes=size_bytes, media_type=media_type, role=role)


def fsync_directory(path):
    """Закрепить directory entry после атомарной публикации файла."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_write(path: Path, data: bytes):
    """Записать рядом с целью, fsync и атомарно заменить конечное имя."""
    atomic_write_chunks(path, (data,))


def atomic_write_chunks(path: Path, chunks):
    """Атомарная публикация потока; ошибка encoder не меняет прежний файл."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            for chunk in chunks:
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path: Path, value: Any):
    """Атомарная запись строго сериализуемого JSON."""
    atomic_write_chunks(path, iter_json_bytes(value))


def safe_path(root: Path, relative: str, *, allow_root=False) -> Path:
    """Запретить absolute/.., скрытые symlink hops и выход из корня проекта."""
    posix = PurePosixPath(relative)
    if (not relative or relative in (".", "/")) and allow_root:
        return root
    if not relative or posix.is_absolute() or ".." in posix.parts or "\\" in relative or "\x00" in relative:
        raise PlannerError("PATH_UNSAFE", "Ожидается относительный путь внутри проекта")
    current = root
    for part in posix.parts:
        current /= part
        if current.is_symlink():
            raise PlannerError("PATH_UNSAFE", "Символические ссылки в проекте запрещены")
    if not current.resolve().is_relative_to(root.resolve()) or current == root:
        raise PlannerError("PATH_UNSAFE", "Путь выходит из проекта")
    if current.exists() and not (current.is_file() or current.is_dir()):
        raise PlannerError("PATH_UNSAFE", "Специальные файлы запрещены")
    return current


class ArtifactCache:
    """Ограниченный LRU байтов: результаты подгружаются по требованию."""

    def __init__(self, max_bytes=32 * 1024 * 1024):
        self.max_bytes, self.size = max_bytes, 0
        self.items = OrderedDict()
        self.lock = threading.RLock()

    def read(self, path: Path, expected_hash: str) -> bytes:
        """Вернуть проверенные байты; большие файлы не удерживать в LRU."""
        key = (str(path), expected_hash, path.stat().st_mtime_ns)
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]
            data = path.read_bytes()
            if digest(data) != expected_hash:
                raise PlannerError("ARTIFACT_CORRUPTED", "Hash артефакта изменился", path=str(path.name))
            if len(data) <= self.max_bytes:
                while self.items and self.size + len(data) > self.max_bytes:
                    _, old = self.items.popitem(last=False)
                    self.size -= len(old)
                self.items[key] = data
                self.size += len(data)
            return data


class ProjectStore:
    """Один data root, переносимые проекты и межпроцессный single-writer lock."""

    def __init__(self, data_root: str | Path, quota_bytes=20 * 1024**3):
        self.root = Path(data_root).resolve()
        self.projects = self.root / "projects"
        self.projects.mkdir(parents=True, exist_ok=True)
        self.quota_bytes = quota_bytes
        self.cache = ArtifactCache()
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        self._held = threading.local()

    def project_path(self, project_id: str) -> Path:
        """Ограничить идентификатор переносимым ASCII slug."""
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", project_id):
            raise PlannerError("PROJECT_ID_INVALID", "Некорректное имя каталога проекта")
        return safe_path(self.projects, project_id)

    @contextlib.contextmanager
    def lock(self, project_id: str):
        """Сериализовать writers между threads и процессами; не изменять MSB конкурентно."""
        root = self.project_path(project_id)
        if not root.is_dir():
            raise PlannerError("PROJECT_NOT_FOUND", "Проект не найден")
        with self._locks_guard:
            local = self._locks.setdefault(project_id, threading.RLock())
        with local:
            held = getattr(self._held, "projects", set())
            if project_id in held:
                yield root
                return
            with safe_path(root, ".writer.lock").open("a+") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                self._held.projects = held | {project_id}
                try:
                    yield root
                finally:
                    self._held.projects = held
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def create(self, project_id: str, title="Научный эксперимент") -> MissionProject:
        """Создать проект; существующий каталог никогда не перезаписывается."""
        root = self.project_path(project_id)
        root.mkdir()
        project = MissionProject(name=project_id)
        project.create_item()
        project.get_item("metadata").title = title
        for directory in PROJECT_DIRECTORIES:
            (root / directory).mkdir(parents=True, exist_ok=True)
        self.save(project_id, project)
        return project

    def open(self, project_id: str) -> MissionProject:
        """Восстановить MSB типы; запуск вычислений при открытии не выполняется."""
        root = self.project_path(project_id)
        path = safe_path(root, "project.json")
        if not path.is_file():
            raise FileNotFoundError("Проект не найден")
        prototype = MissionProject(name=project_id)
        return Manipulator(base_classes=[MissionProject]).load(prototype, path=str(path))

    def _save_unlocked(self, root: Path, project: MissionProject):
        """Использовать MSB save в staging, затем атомарно опубликовать JSON."""
        from planner.domain.publications import validate_publications
        previous = (MissionProject.from_dict(json.loads((root / 'project.json').read_text()))
                    if (root / 'project.json').is_file() else None)
        validate_publications(project, previous=previous)
        temporary = root / "tmp" / f"project-{uuid.uuid4().hex}.json"
        temporary.parent.mkdir(exist_ok=True)
        try:
            Manipulator(base_classes=[MissionProject]).save(project, path=str(temporary))
            # Результат MSB проверяем как strict JSON до публикации.
            serialized = json.loads(temporary.read_text())
            validate_publications(serialized, previous=previous)
            atomic_json(root / "project.json", serialized)
        finally:
            temporary.unlink(missing_ok=True)

    def save(self, project_id: str, project: MissionProject, expected_fingerprint: str | None = None):
        """Сохранить версию, отвергая потерянное обновление от старого клиента."""
        with self.lock(project_id) as root:
            if expected_fingerprint is not None and self.open(project_id).fingerprint() != expected_fingerprint:
                raise PlannerError("REVISION_CONFLICT", "Проект изменён другим запросом; обновите данные")
            self._save_unlocked(root, project)

    def mutate(self, project_id: str, callback, expected_fingerprint: str | None = None):
        """Транзакция на свежем объекте: ошибка callback не меняет сохранённый проект."""
        with self.lock(project_id) as root:
            project = self.open(project_id)
            if expected_fingerprint is not None and project.fingerprint() != expected_fingerprint:
                raise PlannerError("REVISION_CONFLICT", "Проект уже изменён")
            result = callback(project)
            self._save_unlocked(root, project)
            return result

    def list_projects(self) -> list[dict]:
        """Компактный список без чтения тяжёлых artifacts и datasets."""
        result = []
        for root in sorted(self.projects.iterdir()):
            if root.is_symlink() or not (root / "project.json").is_file():
                continue
            try:
                project = self.open(root.name)
                metadata = project.get_item("metadata")
                result.append({"id": root.name, "title": metadata.title, "archived": metadata.archived,
                               "fingerprint": project.fingerprint(), "modified": (root / "project.json").stat().st_mtime})
            except (ValueError, OSError):
                result.append({"id": root.name, "integrity": "error"})
        return result

    def put_artifact(self, project_id: str, data: bytes, *, role="data", media_type="application/json") -> ArtifactRef:
        """Immutable content-addressed запись; одинаковые байты дедуплицируются."""
        sha = digest(data)
        relative = f"objects/sha256/{sha[:2]}/{sha}"
        with self.lock(project_id) as root:
            destination = safe_path(root, relative)
            if not destination.exists():
                self.check_quota(root, len(data))
                atomic_write(destination, data)
            elif file_digest(destination) != sha:
                raise PlannerError("ARTIFACT_CORRUPTED", "Существующий blob повреждён")
        return artifact_reference(sha, len(data), media_type=media_type, role=role)

    def read_artifact(self, project_id: str, reference: ArtifactRef) -> bytes:
        """Проверить hash при lazy load; MSB объект хранит только ссылку."""
        path = safe_path(self.project_path(project_id), reference.relative_path)
        if path.stat().st_size != reference.size_bytes:
            raise PlannerError("ARTIFACT_CORRUPTED", "Размер артефакта изменился")
        return self.cache.read(path, reference.sha256)

    def artifact_path(self, project_id: str, reference: ArtifactRef) -> Path:
        """Resolve a portable reference for a file-based library, checking integrity without a RAM copy."""
        path = safe_path(self.project_path(project_id), reference.relative_path)
        if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
            raise PlannerError('ARTIFACT_CORRUPTED', 'Содержимое артефакта изменилось')
        return path

    def put_artifact_file(self, project_id, source, *, role="data", media_type="application/x-ndjson", expected_reference=None):
        """Потоковая публикация большого файла без загрузки целого dataset в RAM.

source создаёт доверенный worker. Перед активацией повторно проверяется digest
копии; concurrent modification не даёт неверного immutable reference.
"""
        source = Path(source)
        sha, size = file_digest(source), source.stat().st_size
        reference = artifact_reference(sha, size, role=role, media_type=media_type)
        if expected_reference is not None and reference.to_dict() != expected_reference.to_dict():
            raise PlannerError('ARTIFACT_CHANGED', 'Подготовленные байты артефакта изменились до публикации')
        relative = f"objects/sha256/{sha[:2]}/{sha}"
        with self.lock(project_id) as root:
            destination = safe_path(root, relative)
            if not destination.exists():
                self.check_quota(root, size)
                destination.parent.mkdir(parents=True, exist_ok=True)
                descriptor, temporary = tempfile.mkstemp(prefix=".artifact-", dir=destination.parent)
                try:
                    with os.fdopen(descriptor, "wb") as target, source.open("rb") as stream:
                        shutil.copyfileobj(stream, target, length=1024 * 1024)
                        target.flush()
                        os.fsync(target.fileno())
                    if file_digest(Path(temporary)) != sha or Path(temporary).stat().st_size != size:
                        raise PlannerError("ARTIFACT_CHANGED", "Исходный файл изменился во время публикации")
                    os.replace(temporary, destination)
                    fsync_directory(destination.parent)
                finally:
                    Path(temporary).unlink(missing_ok=True)
            elif file_digest(destination) != sha:
                raise PlannerError("ARTIFACT_CORRUPTED", "Существующий blob повреждён")
        return reference

    def check_quota(self, root: Path, additional_bytes: int):
        """Учитывать все обычные файлы проекта и новую запись."""
        # Run checkpoints can be published with rename while CAS holds its
        # own writer lock. Re-enumerate after a vanished name so the renamed
        # file is included. Inspect type and size from the same lstat.
        for attempt in range(3):
            try:
                used = 0
                for path in root.rglob("*"):
                    info = path.lstat()
                    if stat.S_ISREG(info.st_mode):
                        used += info.st_size
                break
            except FileNotFoundError:
                if attempt == 2:
                    raise PlannerError("STORAGE_BUSY", "Файлы проекта меняются во время подсчёта квоты")
        if used + additional_bytes > self.quota_bytes:
            raise PlannerError("QUOTA_EXCEEDED", "Превышен размер хранилища проекта")

    def upload(self, project_id: str, relative: str, data: bytes) -> dict:
        """Сохранить пользовательский файл новой версией только под files/."""
        with self.lock(project_id) as root:
            path = safe_path(root / "files", relative)
            self.check_quota(root, len(data))
            if path.exists():
                archive = root / "files" / ".versions" / f"{uuid.uuid4().hex}-{path.name}"
                archive.parent.mkdir(exist_ok=True)
                shutil.copyfile(path, archive)
            atomic_write(path, data)
            return {"path": relative, "sha256": digest(data), "size_bytes": len(data)}

    def trash(self, project_id: str, relative: str) -> str:
        """Обратимое удаление пользовательского файла вместе с адресом восстановления."""
        with self.lock(project_id) as root:
            path = safe_path(root / "files", relative)
            token = uuid.uuid4().hex
            dest = root / "trash" / token
            dest.mkdir()
            atomic_json(dest / "metadata.json", {"original": relative})
            shutil.move(str(path), dest / "content")
            return token

    def restore(self, project_id: str, token: str):
        """Вернуть файл из корзины, не затерев более новую запись."""
        with self.lock(project_id) as root:
            source = safe_path(root / "trash", token)
            original = json.loads((source / "metadata.json").read_text())["original"]
            target = safe_path(root / "files", original)
            if target.exists():
                raise PlannerError("FILE_EXISTS", "По этому пути уже есть файл")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source / "content"), target)
            shutil.rmtree(source)

    def export_bundle(self, project_id: str, destination: Path) -> Path:
        """Потоковый tar.gz проекта, включая пустые каталоги и hashes файлов."""
        with self.lock(project_id) as root:
            paths = sorted(p for p in root.rglob("*") if (p.is_file() or p.is_dir()) and not p.is_symlink()
                     and p.relative_to(root).parts[0] not in ("tmp", "exports", "trash", ".aps")
                     and p.name != ".writer.lock")
            files = [p for p in paths if p.is_file()]
            hashes = {p.relative_to(root).as_posix(): file_digest(p) for p in files}
            with tarfile.open(destination, "w:gz") as archive:
                for path in paths:
                    archive.add(path, arcname=path.relative_to(root).as_posix(), recursive=False)
                payload = json_bytes(hashes)
                info = tarfile.TarInfo("bundle-checksums.json")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
        return destination

    def import_bundle(self, project_id: str, source: Path, *, initial_project: MissionProject | None = None) -> MissionProject:
        """Только обычные файлы/каталоги; links и выход из корня запрещены."""
        destination = self.project_path(project_id)
        if destination.exists():
            raise PlannerError("PROJECT_EXISTS", "Импорт требует нового имени проекта")
        staging = Path(tempfile.mkdtemp(prefix="import-", dir=self.root))
        try:
            total = 0
            names, files = set(), set()
            with tarfile.open(source, "r:gz") as archive:
                for member in archive:
                    name = PurePosixPath(member.name).as_posix()
                    if (PurePosixPath(name).parts[:1] == (".aps",) or not (member.isfile() or member.isdir()) or name in names
                            or (member.isdir() and member.size != 0)):
                        raise PlannerError("BUNDLE_UNSAFE", "Bundle должен содержать уникальные обычные файлы и каталоги")
                    names.add(name)
                    path = safe_path(staging, member.name)
                    if member.isdir():
                        path.mkdir(parents=True, exist_ok=True)
                        continue
                    files.add(name)
                    total += member.size
                    if total > self.quota_bytes:
                        raise PlannerError("QUOTA_EXCEEDED", "Bundle превышает квоту")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as stream, path.open("wb") as output:
                        shutil.copyfileobj(stream, output)
            hashes = json.loads((staging / "bundle-checksums.json").read_text())
            if files - {"bundle-checksums.json"} != set(hashes):
                raise PlannerError("ARTIFACT_CORRUPTED", "Набор файлов не соответствует manifest")
            for relative, sha in hashes.items():
                if file_digest(safe_path(staging, relative)) != sha:
                    raise PlannerError("ARTIFACT_CORRUPTED", "Контрольная сумма bundle не совпадает")
            project = MissionProject.from_dict(json.loads((staging / "project.json").read_text()))
            if initial_project is not None:
                # A new namespace may start from a pinned input snapshot. The
                # replacement happens in private staging, before any project is published.
                project = MissionProject.from_dict(initial_project.to_dict())
                from planner.domain.publications import validate_publications
                validate_publications(project)
                (staging / 'project.json').unlink()
            project.name = project_id
            (staging / "bundle-checksums.json").unlink()
            # Обязательные рабочие каталоги нужны также в file-only bundle;
            # экспорт намеренно исключает временные каталоги.
            for folder in PROJECT_DIRECTORIES:
                (staging / folder).mkdir(parents=True, exist_ok=True)
            self._save_unlocked(staging, project)
            os.rename(staging, destination)
            return self.open(project_id)
        finally:
            if staging.exists():
                shutil.rmtree(staging)

    def clone(self, source_id: str, target_id: str, *, initial_project: MissionProject | None = None,
              references=None) -> MissionProject:
        """Clone a complete bundle, or just the verified inputs of a self-contained job."""
        if references is not None:
            references = tuple(references)
            if initial_project is None or initial_project.name != source_id:
                raise PlannerError('JOB_INPUT_CHANGED', 'Нужен исходный снимок проекта replay')
            destination = self.project_path(target_id)
            if destination.exists():
                raise PlannerError('PROJECT_EXISTS', 'Для replay нужно новое имя проекта')
            with tempfile.TemporaryDirectory(prefix='.replay-', dir=self.projects) as temporary:
                staged = Path(temporary)/'project'
                for folder in PROJECT_DIRECTORIES:
                    (staged/folder).mkdir(parents=True, exist_ok=True)
                with self.lock(source_id) as source:
                    for ref in references:
                        self.artifact_path(source_id, ref)
                    self._link_artifacts(source, staged, references)
                copy = MissionProject.from_dict(initial_project.to_dict())
                copy.name = target_id
                self._save_unlocked(staged, copy)
                try:
                    destination.mkdir(mode=0o700)
                except FileExistsError as error:
                    raise PlannerError('PROJECT_EXISTS', 'Проект назначения уже существует') from error
                try:
                    staged.replace(destination)
                except OSError:
                    destination.rmdir()
                    raise
                fsync_directory(self.projects)
            return copy
        descriptor, path = tempfile.mkstemp(suffix=".tar.gz", dir=self.root)
        os.close(descriptor)
        try:
            self.export_bundle(source_id, Path(path))
            return self.import_bundle(target_id, Path(path), initial_project=initial_project)
        finally:
            Path(path).unlink(missing_ok=True)

    def link_artifacts(self, source_id, target_id, references):
        """Share exactly the declared immutable CAS blobs with an existing target project."""
        source = self.project_path(source_id)
        with self.lock(target_id) as target:
            self._link_artifacts(source, target, references)

    def _link_artifacts(self, source, target, references):
        links = {}
        for ref in references:
            name = f'objects/sha256/{ref.sha256[:2]}/{ref.sha256}'
            if not re.fullmatch('[a-f0-9]{64}', ref.sha256) or ref.relative_path != name:
                raise PlannerError('ARTIFACT_PATH_INVALID', 'Для копирования нужен неизменяемый CAS ArtifactRef')
            src, dst = safe_path(source, name), safe_path(target, name)
            if not src.is_file() or src.stat().st_size != ref.size_bytes:
                raise PlannerError('ARTIFACT_CORRUPTED', 'Источник не содержит объявленный артефакт')
            if dst.exists():
                if not src.samefile(dst) and (dst.stat().st_size != ref.size_bytes or file_digest(dst) != ref.sha256):
                    raise PlannerError('ARTIFACT_CORRUPTED', 'Конфликт артефакта в новом проекте')
            else:
                links[name] = (src, dst, ref.size_bytes)
        self.check_quota(target, sum(item[2] for item in links.values()))
        for src, dst, _ in links.values():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.link(src, dst, follow_symlinks=False)
            fsync_directory(dst.parent)

    def materialize_fork(self, source_id, project, references):
        """Finish a reserved target, resuming a partial filesystem publication after a crash."""
        if source_id == project.name:
            raise PlannerError('PROJECT_EXISTS', 'Для форка нужен отдельный проект')
        root = self.project_path(project.name)
        root.mkdir(exist_ok=True)
        with self.lock(project.name):
            for directory in PROJECT_DIRECTORIES:
                safe_path(root, directory).mkdir(parents=True, exist_ok=True)
            if (root / 'project.json').exists() and self.open(project.name).fingerprint() != project.fingerprint():
                raise PlannerError('PROJECT_EXISTS', 'Целевой проект уже содержит другую конфигурацию')
            self.link_artifacts(source_id, project.name, references)
            self.save(project.name, project)

    def verify(self, project_id: str) -> dict:
        """Проверить MSB project и все content-addressed blobs без их загрузки в RAM."""
        project = self.open(project_id)
        root = self.project_path(project_id)
        corrupted = []
        count = 0
        for path in (root / "objects" / "sha256").glob("*/*"):
            if path.is_symlink() or not path.is_file() or file_digest(path) != path.name:
                corrupted.append(str(path.relative_to(root)))
            count += 1
        return {"ok": not corrupted, "artifacts_checked": count, "corrupted": corrupted,
                "project_fingerprint": project.fingerprint()}
