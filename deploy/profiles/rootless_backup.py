"""Cold snapshots of the stopped project store and local PostgreSQL cluster."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            with path.open("rb") as stream:
                result[relative] = [
                    "file",
                    path.stat().st_size,
                    hashlib.file_digest(stream, "sha256").hexdigest(),
                ]
        elif stat.S_ISLNK(mode):
            target = os.readlink(path)
            if os.path.isabs(target) or not (path.parent / target).resolve().is_relative_to(root.resolve()):
                raise ValueError(f"2275_BACKUP_LINK_UNSAFE: Для переноса нужна внутренняя относительная ссылка: {relative}")
            result[relative] = ["link", target]
        elif stat.S_ISDIR(mode):
            result[relative] = ["directory"]
        else:
            raise ValueError(f"2283_BACKUP_SPECIAL_FILE: Специальный файл в хранилище: {relative}")
    return result


def capture(config, directory):
    roots = {"data": config["data"]}
    # Preserve pre-upgrade drafts without requiring this directory on new sites.
    legacy = config["state"] / "volumes/ide"
    if legacy.is_dir():
        roots["editors"] = legacy
    if config["profile"] == "server":
        roots["postgres"] = config["state"] / "pgdata"
    if any(directory.resolve().is_relative_to(root.resolve()) for root in roots.values()):
        raise ValueError("2284_BACKUP_TARGET_INSIDE: Каталог резервной копии должен находиться вне сохраняемых деревьев")
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.path.lexists(directory):
        raise FileExistsError(f'2273_BACKUP_EXISTS: {directory}')
    stage = Path(tempfile.mkdtemp(dir=directory.parent))
    try:
        manifest = {}
        for key, original in roots.items():
            before = inventory(original)
            shutil.copytree(original, stage / key, symlinks=True)
            if inventory(stage / key) != before:
                raise ValueError("2282_BACKUP_SOURCE_CHANGED: Содержимое хранилища изменилось при копировании")
            manifest[key] = before
        (stage / "manifest.json").write_text(
            json.dumps(
                {"version": 1, "profile": config["profile"], "trees": manifest},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        stage.rename(directory)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def restore(config, directory, *, replace=False):
    info = json.loads((directory / "manifest.json").read_bytes())
    roots = {"data": config["data"]}
    if "editors" in info.get("trees", {}):
        roots["editors"] = config["state"] / "volumes/ide"
    if config["profile"] == "server":
        roots["postgres"] = config["state"] / "pgdata"
    if (
        info.get("version") != 1
        or info.get("profile") != config["profile"]
        or set(info["trees"]) != set(roots)
    ):
        raise ValueError("2274_BACKUP_LAYOUT_MISMATCH: Снимок относится к другой структуре поставки")
    if any(
        directory.resolve().is_relative_to(target.resolve())
        or target.resolve().is_relative_to(directory.resolve())
        for target in roots.values()
    ):
        raise ValueError("2279_BACKUP_RESTORE_OVERLAP: Каталоги исходной копии и восстановления должны быть раздельными")
    staged, previous, installed = {}, {}, []
    try:
        for name, target in roots.items():
            if os.path.lexists(target) and (
                target.is_symlink() or not target.is_dir() or not replace and any(target.iterdir())
            ):
                raise ValueError(f"2285_BACKUP_TARGET_OCCUPIED: Для восстановления нужен пустой каталог: {target}")
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            base = Path(tempfile.mkdtemp(prefix=".aps-restore-", dir=target.parent))
            staged[name] = base
            shutil.copytree(directory / name, base / "tree", symlinks=True)
            if inventory(base / "tree") != info["trees"][name]:
                raise ValueError("2278_BACKUP_RESTORE_HASH: Хеши восстановленных файлов расходятся с manifest")
        for name, target in roots.items():
            if target.exists():
                preserved = target.with_name(target.name + ".before-restore-" + uuid.uuid4().hex)
                target.rename(preserved)
                previous[name] = preserved
            (staged[name] / "tree").rename(target)
            installed.append(name)
    except BaseException:
        for name in reversed(list(roots)):
            target = roots[name]
            if name in installed:
                target.rename(staged[name] / "tree")
            if name in previous:
                previous[name].rename(target)
        raise
    finally:
        for base in staged.values():
            shutil.rmtree(base)
    return {name: str(path) for name, path in previous.items()}
