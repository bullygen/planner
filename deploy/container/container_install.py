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
import tempfile
import uuid

REPOSITORY = Path(__file__).resolve().parents[2]
PYTHON_VERSION = '3.12.12'


def command(argv, *, env, cwd=REPOSITORY, capture=False):
    print('Запуск: ' + ' '.join(map(str, argv)), flush=True)
    result = subprocess.run(list(map(str, argv)), cwd=cwd, env=env, check=True,
                            stdout=subprocess.PIPE if capture else None, text=True)
    return result.stdout if capture else None


def install_data_root(state, explicit):
    if explicit:
        return Path(explicit).resolve()
    if (state / 'active').exists():
        previous = json.loads((state / 'active/installation.json').read_text())
        saved = previous['data_root']
        if not saved or not Path(saved).is_absolute():
            raise RuntimeError('2295_CONTAINER_DATA_ROOT_INVALID: Некорректный data_root в паспорте активной установки')
        return Path(saved)
    default = REPOSITORY / 'build/aps'
    if not default.exists() and (REPOSITORY / 'data/projects').is_dir():
        return REPOSITORY / 'data'
    return default


def install(state, data, *, soap=True, build_jobs=2, science=True):
    """Никаких Podman/systemd/host-команд, автоматических миссий или обучения."""
    state = state.resolve()
    data = install_data_root(state, data)
    release = state / 'releases' / uuid.uuid4().hex
    release.mkdir(parents=True)
    wheels = release / 'wheels'
    wheels.mkdir()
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
               MISSION_PLANNER_SOAP_ROOT=str(REPOSITORY / 'external/spacecraft/soap_runtime'),
               PIP_DISABLE_PIP_VERSION_CHECK='1')

    def run(*args, capture=False):
        return command(args, env=env, capture=capture)

    def build_provider_wheel(source, prefix):
        with tempfile.TemporaryDirectory(dir=release, prefix='provider-build-') as temporary:
            staging = Path(temporary) / source.name
            shutil.copytree(source, staging, ignore=shutil.ignore_patterns(
                'build', 'dist', '*.egg-info', '__pycache__', '*.pyc'))
            run(python, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--wheel-dir', wheels, staging)
        wheel, = wheels.glob(prefix + '-*.whl')
        return wheel

    revision = run('git', 'rev-parse', '--verify', 'HEAD', capture=True).strip() if science else None
    run(uv, 'python', 'install', PYTHON_VERSION)
    run(uv, 'venv', '--managed-python', '--python', PYTHON_VERSION, venv)
    run(uv, 'pip', 'install', '--python', python, '-r', manifests / 'container-bootstrap.lock')
    env['PATH'] = str(venv / 'bin') + os.pathsep + env.get('PATH', '')
    env['VIRTUAL_ENV'] = str(venv)
    run(python, '-m', 'pip', 'install', '-r', manifests / 'requirements-build.lock')
    run(python, '-m', 'pip', 'install', '-r', manifests / 'requirements-container-build.lock')
    run(python, 'scripts/planner/dependencies.py', 'sync', *(['--with-science'] if science else []))
    run(python, 'scripts/planner/dependencies.py', 'wheel')
    gds_receipts = json.loads((REPOSITORY / 'build/wheels/receipts.json').read_text())
    if not gds_receipts:
        raise RuntimeError('2287_BUILD_GDS_RECEIPT_MISSING: Нет receipt сборки GDS')
    def copy_built_wheel(item, prefix):
        filename = item['file']
        if Path(filename).name != filename or not filename.startswith(prefix + '-') or not filename.endswith('.whl'):
            raise RuntimeError(f'2291_BUILD_WHEEL_NAME_INVALID: Некорректное имя wheel в receipt {prefix}')
        path = REPOSITORY / 'build/wheels' / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise RuntimeError(f'2290_BUILD_WHEEL_HASH_MISMATCH: SHA256 wheel {prefix} не соответствует receipt')
        return shutil.copy2(path, wheels / path.name)

    for item in gds_receipts:
        copy_built_wheel(item, 'asc_gds')
    run(python, 'scripts/planner/dependencies.py', 'soap-adapter-wheel')
    adapter = json.loads((REPOSITORY / 'build/wheels/soap-adapter-receipt.json').read_text())
    copy_built_wheel(adapter, 'asc_soap_adapter')
    pypi = release / 'requirements-pypi.lock'
    pypi.write_text('\n'.join(line for line in (manifests / 'requirements.lock').read_text().splitlines()
                               if not line.startswith(('asc-gds==', 'asc-soap-adapter=='))) + '\n')
    run(python, '-m', 'pip', 'wheel', '--wheel-dir', wheels, '-r', pypi)
    run(python, '-m', 'pip', 'install', '--no-index', '--find-links', wheels,
        '-r', manifests / 'requirements.lock')
    app_lock = manifests / 'requirements-app.lock'
    run(python, '-m', 'pip', 'wheel', '--no-deps', '--wheel-dir', wheels, '-r', app_lock)
    run(python, '-m', 'pip', 'install', '--no-index', '--find-links', wheels, '-r', app_lock)
    training = manifests / 'requirements-training-cpu.lock'
    run(python, '-m', 'pip', 'wheel', '--wheel-dir', wheels, '-r', training)
    run(python, '-m', 'pip', 'install', '--no-index', '--find-links', wheels, '-r', training)
    # Свежая сборочная папка не переносит удалённые модули прежнего wheel.
    run(python, 'setup.py', 'build', '--build-base', release / 'package-build',
        'bdist_wheel', '--bdist-dir', release / 'package-stage', '--dist-dir', wheels)
    packages = list(wheels.glob('asc_mission_planner-*.whl'))
    if len(packages) != 1:
        raise RuntimeError('2289_BUILD_WHEEL_COUNT: Сборка должна создать ровно один APS wheel')
    run(python, '-m', 'pip', 'install', '--no-deps', packages[0])
    run(python, 'scripts/app/build_image_web.py')
    run(python, 'scripts/app/build_consumer.py', 'wheel', '--output', release)
    app_packages = list(wheels.glob('aps_app-*.whl'))
    if len(app_packages) != 1:
        raise RuntimeError('2289_BUILD_WHEEL_COUNT: Сборка должна создать ровно один wheel приложения APS')
    run(python, '-m', 'pip', 'install', '--no-deps', app_packages[0])
    if science:
        run(python, 'scripts/planner/dependencies.py', 'ariadna-wheel')
        built = json.loads((REPOSITORY / 'build/wheels/ariadna-receipt.json').read_text())
        run(python, '-m', 'pip', 'install', '--no-index', copy_built_wheel(built, 'asc_ariadna_runtime'))
        plugin = REPOSITORY / 'external/learning/decision_transformer'
        plugin_wheel = build_provider_wheel(plugin, 'asc_aps_decision_transformer')
        run(python, '-m', 'pip', 'install', '-r', plugin / 'requirements-extra.lock', plugin_wheel)
        run(python, '-I', '-c', 'import ariadna, ariadna_data, aps_decision_transformer; '
            'import torch, numpy; from transformers import DecisionTransformerModel; '
            'torch.from_numpy(numpy.empty(0))')
    run(python, '-m', 'pip', 'check')
    # Keep local material out of the installation even in checkouts made before docs/personal.
    def private_notes(folder, names):
        if Path(folder).name == 'sources':
            return {'project', 'articles'}
        return {'personal', 'agents'}

    shutil.copytree(REPOSITORY / 'docs', release / 'docs', ignore=private_notes)
    check_revision = ['--expected-planner-revision', revision] if science else []
    runtime = json.loads(run(python, '-I', 'scripts/app/check_runtime.py', *check_revision, capture=True))
    if runtime.get('status') != 'passed' or runtime.get('scientific_jobs_started') != 0:
        raise RuntimeError('2308_CONTAINER_RUNTIME_CHECK_FAILED: Установленный runtime не прошёл проверку')
    (release / 'installed-python.lock').write_text(run(python, '-m', 'pip', 'freeze', capture=True))
    (release / 'installed-os.lock').write_text(run('dpkg-query', '-W', capture=True))
    soap_status = None
    if soap:
        if science:
            run(python, '-I', 'deploy/container/container_inputs.py', data)
        prepare = [] if science else ['--prepare-only']
        soap_status = json.loads(run(python, 'scripts/planner/dependencies.py', 'soap', *prepare,
                                     '--data-root', data, capture=True))
        if science and (soap_status.get('state') != 'READY' or
                        (soap_status.get('active') or {}).get('certified') is not True):
            raise RuntimeError('2310_CONTAINER_SOAP_CERTIFICATION_FAILED: SOAP не прошёл сертификацию с данными проекта')
    receipt = {'schema': 'aps-container-install-1.0', 'python': PYTHON_VERSION,
               'documentation': {'format': 'markdown', 'path': str(release / 'docs')},
               'data_root': str(data), 'soap': soap, 'soap_status': soap_status, 'runtime': runtime,
               'science': science, 'source_commit': runtime['planner_source']['git_commit'],
               'source_lock_sha256': hashlib.sha256((manifests / 'sources.lock.json').read_bytes()).hexdigest()}
    (release / 'installation.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    link = state / ('active-' + uuid.uuid4().hex)
    link.symlink_to(release, target_is_directory=True)
    link.replace(state / 'active')
    print('Установка завершена.', flush=True)
    if science:
        print(f'Активная ревизия APS {receipt["source_commit"]}', flush=True)
    if soap_status and soap_status['state'] == 'AWAITING_INPUTS':
        print(f'SOAP собран. Скопируйте данные в {data / "projects/model-inputs/models/soap/Files"}, затем выполните '
              'bash deploy/container-install.sh --finalize-soap', flush=True)
    else:
        print('Запуск: bash deploy/container-start.sh', flush=True)
    return receipt


def finalize_soap(state):
    """Проверить загруженные Files и активировать готовый SOAP из установленного venv."""
    active = (state / 'active').resolve()
    receipt_path = active / 'installation.json'
    receipt = json.loads(receipt_path.read_text())
    if not receipt.get('soap'):
        raise RuntimeError('2311_CONTAINER_SOAP_DISABLED: Эта установка создана с --without-soap; сначала выполните обычную установку')
    env = {key: value for key, value in os.environ.items()
           if key not in {'PYTHONPATH', 'PYTHONHOME', 'MISSION_PLANNER_SOAP_ROOT'}}
    python = active / 'venv/bin/python'
    env.update(VIRTUAL_ENV=str(active / 'venv'), MISSION_PLANNER_DATA=receipt['data_root'],
               PATH=str(python.parent) + os.pathsep + env.get('PATH', ''),
               MISSION_PLANNER_SOAP_ROOT=str(REPOSITORY / 'external/spacecraft/soap_runtime'),
               OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    status = json.loads(command([python, 'scripts/planner/dependencies.py', 'soap', '--data-root', receipt['data_root']],
                                env=env, capture=True))
    receipt['soap_status'] = status
    temporary = receipt_path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(receipt_path)
    print('SOAP проверен и активирован. Запуск: bash deploy/container-start.sh', flush=True)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--without-soap', action='store_true')
    mode.add_argument('--prepare-soap', action='store_true')
    mode.add_argument('--finalize-soap', action='store_true')
    mode.add_argument('--with-science', action='store_true')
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
        raise SystemExit('2302_CONTAINER_INSTALL_ENTRYPOINT: Запускайте bash deploy/container-install.sh') from None
    if args.finalize_soap:
        try:
            finalize_soap(state)
        except subprocess.CalledProcessError as exc:
            raise SystemExit(f'2310_CONTAINER_SOAP_CERTIFICATION_FAILED: Проверка SOAP не завершена (код {exc.returncode}); причина указана выше. '
                             'После исправления входов повторите --finalize-soap.') from None
    else:
        install(state, os.environ.get('APS_DATA_ROOT'), soap=not args.without_soap,
                build_jobs=int(os.environ.get('APS_BUILD_JOBS', '2')),
                science=not (args.without_soap or args.prepare_soap))


if __name__ == '__main__':
    main()
