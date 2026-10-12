"""Сборка pinned APS/GDS/SOAP в текущем контейнере; вызывается install.sh.

Каждая установка получает отдельный venv. active меняется только после
проверок. Обновление запрещено при работающем container-start.sh.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

REPOSITORY = Path(__file__).resolve().parents[1]
PYTHON_VERSION = '3.12.12'


def command(argv, *, env, cwd=REPOSITORY, capture=False):
    print('→ ' + ' '.join(map(str, argv)), flush=True)
    result = subprocess.run(list(map(str, argv)), cwd=cwd, env=env, check=True,
                            stdout=subprocess.PIPE if capture else None, text=True)
    return result.stdout if capture else None


def install(state, data, *, soap=True, build_jobs=2):
    """Никаких Podman/systemd/host-команд, автоматических миссий или обучения."""
    state, data = state.resolve(), data.resolve()
    release = state / 'releases' / uuid.uuid4().hex
    release.mkdir(parents=True)
    data.mkdir(parents=True, exist_ok=True)
    manifests = REPOSITORY / 'external/dependency_manifests'
    uv = state / 'bootstrap/bin/uv'
    venv = release / 'venv'
    python = venv / 'bin/python'
    env = {key: value for key, value in os.environ.items()
           if key not in {'PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'MISSION_PLANNER_RESOURCE_CAPS', 'MISSION_PLANNER_AUTH_MODE'}}
    env.update(UV_PYTHON_INSTALL_DIR=str(state / 'python'), UV_PYTHON_BIN_DIR=str(state / 'bin'),
               UV_CACHE_DIR=str(state / 'uv-cache'), PIP_CACHE_DIR=str(state / 'pip-cache'),
               CMAKE_BUILD_PARALLEL_LEVEL=str(build_jobs), MAKEFLAGS=f'-j{build_jobs}',
               OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
               MISSION_PLANNER_DATA=str(data), MPLCONFIGDIR=str(state / 'matplotlib'),
               PIP_DISABLE_PIP_VERSION_CHECK='1')

    def run(*args, capture=False):
        return command(args, env=env, capture=capture)

    run(uv, 'python', 'install', PYTHON_VERSION)
    run(uv, 'venv', '--managed-python', '--python', PYTHON_VERSION, venv)
    run(uv, 'pip', 'install', '--python', python, '-r', manifests / 'container-bootstrap.lock')
    env['PATH'] = str(venv / 'bin') + os.pathsep + env.get('PATH', '')
    env['VIRTUAL_ENV'] = str(venv)
    if soap:
        # Не тратить время на C++/PyTorch при отсутствующих научных inputs/libs.
        run(python, 'scripts/dependencies.py', 'verify-assets', '--data-root', data)
    run(python, '-m', 'pip', 'install', '-r', manifests / 'requirements-build.lock')
    run(python, '-m', 'pip', 'install', '-r', manifests / 'requirements-container-build.lock')
    run(python, 'scripts/dependencies.py', 'sync')
    run(python, 'scripts/dependencies.py', 'wheel')
    wheels = release / 'wheels'
    wheels.mkdir()
    gds_receipts = json.loads((REPOSITORY / 'build/wheels/receipts.json').read_text())
    if not gds_receipts:
        raise RuntimeError('Нет receipt сборки GDS')
    for item in gds_receipts:
        filename = item['file']
        if Path(filename).name != filename or not filename.startswith('asc_gds-') or not filename.endswith('.whl'):
            raise RuntimeError('Некорректное имя wheel в receipt GDS')
        path = REPOSITORY / 'build/wheels' / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise RuntimeError('SHA256 GDS wheel не соответствует receipt')
        shutil.copy2(path, wheels / path.name)
    pypi = release / 'requirements-pypi.lock'
    pypi.write_text('\n'.join(line for line in (manifests / 'requirements.lock').read_text().splitlines()
                               if not line.startswith('asc-gds==')) + '\n')
    run(python, '-m', 'pip', 'wheel', '--wheel-dir', wheels, '-r', pypi)
    run(python, '-m', 'pip', 'install', '--no-index', '--find-links', wheels,
        '-r', manifests / 'requirements.lock')
    for name in ('requirements-training-cpu.lock', 'requirements-docs.lock'):
        run(python, '-m', 'pip', 'wheel', '--wheel-dir', wheels, '-r', manifests / name)
        run(python, '-m', 'pip', 'install', '--no-index', '--find-links', wheels, '-r', manifests / name)
    # Свежая сборочная папка не переносит удалённые модули прежнего wheel.
    run(python, 'setup.py', 'build', '--build-base', release / 'package-build',
        'bdist_wheel', '--bdist-dir', release / 'package-stage', '--dist-dir', wheels)
    packages = list(wheels.glob('asc_mission_planner-*.whl'))
    if len(packages) != 1:
        raise RuntimeError('Сборка должна создать ровно один APS wheel')
    run(python, '-m', 'pip', 'install', '--no-deps', packages[0])
    run(python, '-m', 'pip', 'check')
    run(python, 'scripts/build_docs.py', '--output', release / 'docs')
    runtime = json.loads(run(python, '-I', 'scripts/check_runtime.py', '--docs-root', release / 'docs', capture=True))
    if runtime.get('status') != 'passed' or runtime.get('scientific_jobs_started') != 0:
        raise RuntimeError('Установленный runtime не прошёл проверку')
    if soap:
        run(python, 'scripts/dependencies.py', 'soap', '--data-root', data)
    (release / 'installed-python.lock').write_text(run(python, '-m', 'pip', 'freeze', capture=True))
    (release / 'installed-os.lock').write_text(run('dpkg-query', '-W', capture=True))
    receipt = {'schema': 'aps-container-install-1.0', 'python': PYTHON_VERSION,
               'data_root': str(data), 'soap': soap, 'runtime': runtime,
               'source_lock_sha256': hashlib.sha256((manifests / 'sources.lock.json').read_bytes()).hexdigest()}
    (release / 'installation.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    link = state / ('active-' + uuid.uuid4().hex)
    link.symlink_to(release, target_is_directory=True)
    link.replace(state / 'active')
    print('Установка завершена. Запуск: bash deploy/container-start.sh', flush=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--without-soap', action='store_true')
    args = parser.parse_args()
    # FD 9 удерживается shell bootstrap и наследуется через exec.
    # Прямой запуск Python не должен обходить защиту работающего сервиса.
    import fcntl
    state = Path(os.environ.get('APS_CONTAINER_STATE', REPOSITORY / 'build/container')).resolve()
    try:
        held = os.fstat(9)
        expected = (state / 'service.lock').stat()
        if (held.st_dev, held.st_ino) != (expected.st_dev, expected.st_ino):
            raise OSError('wrong lock')
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit('Запускайте bash deploy/container-install.sh') from None
    install(state, Path(os.environ.get('APS_DATA_ROOT', REPOSITORY / 'data')),
            soap=not args.without_soap, build_jobs=int(os.environ.get('APS_BUILD_JOBS', '2')))


if __name__ == '__main__':
    main()
