"""Start code-server after the same kernel verification gate used by jobs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile

from aps_app.launcher.entrypoint import wait_for_gate


def open_project(volume, source):
    from aps_app.workspaces.source.git import MAX_FILE, MAX_FILES, MAX_TREE, file_path
    from planner.errors import PlannerError
    from planner.storage.local_project_store import atomic_json, atomic_write, safe_path

    project = volume / 'project'
    if os.path.lexists(project) and (project.is_symlink() or not project.is_dir()):
        raise ValueError('Каталог личного проекта IDE недоступен')
    saved = safe_path(volume, '.aps/source-snapshot.json')
    before = None
    if saved.is_file() and saved.stat().st_size <= 128 * 1024:
        try:
            before = json.loads(saved.read_bytes())
        except ValueError:
            pass
    initial = Path(tempfile.mkdtemp(prefix='.project-', dir=volume))
    try:
        hashes = {}
        with ZipFile(source) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES + 1 or sum(item.file_size for item in entries) > MAX_TREE + 8192:
                raise ValueError('Архив IDE превышает предел файлов проекта')
            for item in entries:
                name = item.filename
                if name != '.aps/workspace.json':
                    file_path(name)
                if item.file_size > MAX_FILE or item.is_dir():
                    raise ValueError('Некорректный файл проекта IDE')
                path = initial / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as data, path.open('xb') as output:
                    shutil.copyfileobj(data, output)
                hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if not project.exists():
            initial.rename(project)
        elif isinstance(before, dict):
            for name, new_hash in hashes.items():
                try:
                    target = safe_path(project,name)
                except PlannerError:
                    continue  # Keep private links and edits intact.
                previous = before.get(name)
                if target.exists():
                    if not target.is_file() or target.stat().st_size > MAX_FILE:
                        continue
                    current = hashlib.sha256(target.read_bytes()).hexdigest()
                    if current == new_hash or current != previous:
                        continue
                elif previous is not None:
                    continue  # A local deletion is a draft too.
                if any(parent.exists() and not parent.is_dir() for parent in target.parents if project in parent.parents):
                    continue
                atomic_write(target,(initial/name).read_bytes())
        # Without a previous snapshot, preserve every existing file and local
        # deletion. Later updates can compare against this accepted archive.
        atomic_json(saved, hashes)
    finally:
        if initial.exists():
            shutil.rmtree(initial)
    return project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--identity', required=True)
    parser.add_argument('--timeout', required=True, type=int)
    parser.add_argument('--idle', required=True, type=int)
    args = parser.parse_args()
    wait_for_gate('/input', args.identity, args.timeout)
    volume = Path('/workspace')
    project = open_project(volume, '/input/workspace.zip')
    (volume / 'home').mkdir(exist_ok=True)
    executable = '/opt/aps/ide/code-server/bin/code-server'
    os.execv(executable, [executable, '--auth', 'none', '--socket', '/run/aps-ide/ide.sock', '--socket-mode', '0600',
             '--disable-telemetry', '--disable-update-check', '--disable-proxy', '--idle-timeout-seconds', str(args.idle),
             '--user-data-dir', '/workspace/.aps/ide', '--extensions-dir', '/opt/aps/ide/extensions', str(project)])


if __name__ == '__main__':
    main()
