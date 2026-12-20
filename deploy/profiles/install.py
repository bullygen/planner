"""Install a planner wheel or activate the existing trusted rootless deployment."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[2]


def check_library(python, wheel_hash):
    command = """
from importlib import metadata
from pathlib import Path
import json, sys
import planner
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject
dist = metadata.distribution('asc-mission-planner')
source = json.loads(dist.read_text('direct_url.json'))
assert source['archive_info']['hashes']['sha256'] == sys.argv[1]
assert Path(planner.__file__).resolve() == Path(dist.locate_file('planner/__init__.py')).resolve()
project = MissionProject(name='installation')
with MissionPlanner(project, plugins=()) as engine:
    engine.configure(project, entity=DataProduct(name='sample', format_id='check', data={'count': 1}).to_dict())
    assert engine.inspect(project.get_item('sample'), get='data') == {'count': 1}
"""
    subprocess.run([python, '-I', '-c', command, wheel_hash], check=True)


def install_library(prefix, wheel, wheelhouse):
    if sys.version_info < (3, 12):
        raise ValueError('2366_INSTALL_PYTHON_VERSION: Для установки planner нужен Python 3.12 или новее')
    wheel = wheel.resolve(strict=True)
    if not wheel.name.startswith('asc_mission_planner-') or wheel.suffix != '.whl':
        raise ValueError('2363_INSTALL_PLANNER_WHEEL: Укажите wheel asc-mission-planner')
    with wheel.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    prefix.mkdir(mode=0o700, parents=True, exist_ok=True)
    releases = prefix / 'releases'
    active = prefix / 'active'
    with (prefix / '.install.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if releases.is_symlink():
            raise ValueError('2367_INSTALL_RELEASE_PATH: Каталог releases должен находиться внутри установки')
        previous = None
        if active.exists() or active.is_symlink():
            if not active.is_symlink() or active.resolve().parent != releases:
                raise ValueError('2355_INSTALL_ACTIVE_OCCUPIED: Путь active занят другой установкой')
            previous = active.resolve()
        releases.mkdir(mode=0o700, exist_ok=True)
        tag = f'{sys.implementation.cache_tag}-{checksum}-'
        if previous and previous.name.startswith(tag):
            check_library(previous / 'bin/python', checksum)
            release = previous
        else:
            # Keep the venv at its final path, including the absolute shebangs.
            # A stopped installer leaves the active link at the working release.
            release = Path(tempfile.mkdtemp(prefix=tag, dir=releases))
            python = release / 'bin/python'
            try:
                subprocess.run([sys.executable, '-I', '-m', 'venv', release], check=True)
                options = ['--no-index', '--find-links', str(wheelhouse.resolve(strict=True))] if wheelhouse else []
                subprocess.run([python, '-I', '-m', 'pip', '--disable-pip-version-check', 'install',
                                *options, '--constraint', ROOT / 'external/dependency_manifests/requirements.lock', wheel], check=True)
                check_library(python, checksum)
            except BaseException:
                shutil.rmtree(release)
                raise
        link = prefix / ('.active-' + uuid.uuid4().hex)
        try:
            link.symlink_to(release.relative_to(prefix), target_is_directory=True)
            link.replace(active)
        finally:
            link.unlink(missing_ok=True)
    print(json.dumps({'profile': 'library', 'python': str(active / 'bin/python'), 'wheel_sha256': checksum}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True, choices=('library', 'local', 'server', 'demo-trusted'))
    parser.add_argument('--action', choices=('install','start','stop','backup','restore','rollback'), default='install')
    parser.add_argument('--data-dir', type=Path, help='Хранилище APS')
    parser.add_argument('--hostname', help='DNS-имя HTTPS API')
    parser.add_argument('--offline', action='store_true', help='Использовать предварительно загруженные образы и wheel')
    parser.add_argument('--backup-dir', type=Path, help='Каталог холодной резервной копии')
    parser.add_argument('--recovery-key', type=Path, help='Отдельный ключ восстановления секретов')
    parser.add_argument('--prefix', type=Path, help='Каталог установок библиотеки')
    parser.add_argument('--wheel', type=Path, help='Wheel planner для выбранного Python')
    parser.add_argument('--wheelhouse', type=Path, help='Установить зависимости без обращения к индексу пакетов')
    parser.add_argument('--config', type=Path, help='JSON доверенной установки Quadlet')
    args = parser.parse_args()
    if args.profile in ('local', 'server'):
        if args.wheel:
            parser.error('2369_INSTALL_WHEEL_SCOPE: --wheel относится к установке библиотеки')
        sys.path.insert(0, str(ROOT/'deploy/profiles'))
        from rootless import install_profile
        install_profile(args)
        return
    if args.action != 'install' or args.backup_dir or args.recovery_key or args.data_dir or args.hostname:
        parser.error('2365_INSTALL_PROFILE_REQUIRED: Для операций с изолированными службами выберите local или server')
    if args.profile == 'library':
        if args.config:
            parser.error('2356_INSTALL_CONFIG_SCOPE: --config относится к установке приложения')
        if args.offline and not args.wheelhouse:
            parser.error('2368_INSTALL_WHEELHOUSE_REQUIRED: Для автономной установки укажите --wheelhouse')
        wheels = [args.wheel] if args.wheel else list((ROOT / 'build/wheels').glob('asc_mission_planner-*.whl'))
        if len(wheels) != 1:
            parser.error('2363_INSTALL_PLANNER_WHEEL: Выберите wheel библиотеки через --wheel')
        prefix = args.prefix or Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'aps/library'
        install_library(prefix.expanduser().resolve(), wheels[0], args.wheelhouse)
        return
    if not args.config or args.prefix or args.wheel or args.wheelhouse:
        parser.error('2357_INSTALL_DEMO_CONFIG: Для demo-trusted укажите --config с настройками rootless-установки')
    doctor = ROOT / 'src/app/backend/deploy/doctor.py'
    probe = subprocess.run([sys.executable, '-I', doctor, '--profile', 'local', '--runtime'],
                           capture_output=True, text=True)
    if probe.returncode not in (0, 2) or not probe.stdout:
        raise SystemExit('2364_INSTALL_PODMAN_PROBE: ' + (probe.stderr or 'Не удалось проверить rootless Podman'))
    report = json.loads(probe.stdout)
    if report['missing']:
        print(probe.stdout, end='')
        raise SystemExit(2)
    subprocess.run([sys.executable, '-I', ROOT / 'deploy/profiles/deploy.py', 'up', '--config', args.config], check=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'2660_DEPLOY_COMMAND_FAILED: Проверьте установку. {error}') from None
    except ValueError as error:
        raise SystemExit(str(error)) from None
