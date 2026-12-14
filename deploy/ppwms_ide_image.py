"""Prepare the private code-server image and host launcher from one APS release."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PODMAN = ('podman', '--remote=false')
IMAGE = 'localhost/aps-ppwms-ide'


def run(*args, capture=False):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE if capture else None, check=True)
    return result.stdout.strip() if capture else ''


def stage_editor(stage, wheels):
    extension = ROOT / 'src/app/ide_extension'
    pin = json.loads((extension / 'runtime.json').read_bytes())
    archive = ROOT / 'build/tools/archives' / pin['url'].rsplit('/', 1)[-1]
    checksum = hashlib.sha256()
    with (archive.open('rb') if archive.is_file() else urlopen(pin['url'], timeout=90)) as source, (
        stage / 'code-server.tar.gz'
    ).open('xb') as target:
        while chunk := source.read(1024**2):
            if target.tell() + len(chunk) > pin['size_bytes']:
                raise ValueError('Размер архива code-server превышает ожидаемый')
            target.write(chunk)
            checksum.update(chunk)
        if target.tell() != pin['size_bytes'] or checksum.hexdigest() != pin['sha256']:
            raise ValueError('Размер или SHA-256 архива code-server отличается от runtime.json')
    shutil.copyfile(ROOT / 'deploy/ide.Dockerfile', stage / 'Dockerfile')
    shutil.copyfile(extension / 'runtime.json', stage / 'runtime.json')
    (stage / 'extension').mkdir(mode=0o755)
    # The container runs with the operator's UID, not necessarily the image's default UID.
    (stage / 'extension').chmod(0o755)
    for path in [*extension.glob('*.cjs'), *(extension / name for name in ('package.json', 'LICENSE.txt', 'README.md'))]:
        shutil.copyfile(path, stage / 'extension' / path.name)
        (stage / 'extension' / path.name).chmod(0o644)
    (stage / 'wheels').mkdir()
    for path in wheels.glob('*.whl'):
        if path.is_symlink() or not path.is_file():
            raise ValueError('Пакет установки должен быть обычным файлом')
        shutil.copyfile(path, stage / 'wheels' / path.name)


def prepare(wheels: Path, state: Path, revision: str) -> tuple[str, Path]:
    """The host installer checks ownership and serializes calls for this state."""
    planner, = wheels.glob('asc_mission_planner-*.whl')
    app, = wheels.glob('aps_app-*.whl')
    with ZipFile(planner) as package:
        source = json.loads(package.read('planner/build-source.json'))
    if not re.fullmatch('[a-f0-9]{40}', revision) or source.get('git_commit') != revision:
        raise ValueError('Выбраны пакеты другой ревизии APS')
    tag = IMAGE + ':' + revision
    with tempfile.TemporaryDirectory(prefix='ide-build-', dir=state) as directory:
        stage_editor(Path(directory), wheels)
        run(*PODMAN, 'build', '--jobs=1', '--tag', tag, directory)
    digest = run(*PODMAN, 'image', 'inspect', '--format', '{{.Digest}}', tag, capture=True)
    if not re.fullmatch('sha256:[a-f0-9]{64}', digest):
        raise ValueError('Podman не подтвердил digest образа code-server')
    image = IMAGE + '@' + digest
    extensions = run(*PODMAN, 'run', '--rm', '--pull=never', '--network=none', '--read-only',
        '--userns=keep-id', '--user', f'{os.getuid()}:{os.getgid()}', '--cap-drop=ALL',
        '--security-opt=no-new-privileges', '--tmpfs', '/tmp:rw,nosuid,nodev,noexec,size=64m',
        '--unsetenv-all', '--env', 'HOME=/tmp', '--env', 'PATH=/opt/venv/bin:/usr/bin:/bin',
        '--entrypoint', '/opt/aps/ide/code-server/bin/code-server', image,
        '--user-data-dir=/tmp/code-data', '--extensions-dir=/opt/aps/ide/extensions',
        '--list-extensions', capture=True)
    if 'aps.aps-workspace' not in extensions.splitlines():
        raise ValueError('В code-server отсутствует расширение APS')

    release = state / digest.removeprefix('sha256:')
    python = release / 'venv/bin/python'
    ready = release / 'ready'
    release.mkdir(mode=0o700, exist_ok=True)
    if not ready.exists():
        run('python3.12', '-I', '-m', 'venv', '--clear', release / 'venv')
        run(python, '-I', '-m', 'pip', '--isolated', 'install', '--no-index', '--only-binary=:all:',
            '--find-links', wheels, app, planner)
    run(python, '-I', '-m', 'aps_app.launcher', '--help', capture=True)
    run(python, '-I', '-c', 'from aps_app.workspaces.launch import WorkspacePolicy, WorkspaceDriver')
    ready.touch(mode=0o600)
    return image, python
