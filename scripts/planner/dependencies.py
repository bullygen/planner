#!/usr/bin/env python3
"""Внешние Git-зависимости из external/dependency_manifests/sources.lock.json."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from email import message_from_bytes
from pathlib import Path
from zipfile import ZipFile

REPOSITORY = Path(__file__).resolve().parents[2]
MANIFESTS = REPOSITORY / "external" / "dependency_manifests"
SOURCE_LOCK = MANIFESTS / "sources.lock.json"


def command(arguments, *, cwd=None, env=None):
    """Фиксированный argv, shell=False; ошибки Git/CMake не скрываются."""
    return subprocess.run(arguments, cwd=cwd, env=env, check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def read_lock():
    """Версии хранятся в external/dependency_manifests и проверяются обычным diff."""
    return json.loads(SOURCE_LOCK.read_text())


def checkout_path(configuration):
    """Checkout location belongs to the shared dependency manifest."""
    relative = Path(configuration['path'])
    if relative.is_absolute() or '..' in relative.parts:
        raise RuntimeError('Checkout path must be relative to external/')
    return REPOSITORY / 'external' / relative


def source_state(name, configuration):
    """Сравнить checkout, remote origin и exact commit с декларацией зависимостей."""
    directory = checkout_path(configuration)
    if not (directory / ".git").exists():
        return {"name": name, "path": str(directory), "state": "missing"}
    commit = command(["git", "rev-parse", "HEAD"], cwd=directory)
    remote = command(["git", "remote", "get-url", "origin"], cwd=directory)
    dirty = command(["git", "status", "--porcelain", "--untracked-files=no"], cwd=directory)
    valid = commit == configuration["commit"] and remote.removesuffix(".git") == configuration["url"].removesuffix(".git") and not dirty
    return {"name": name, "path": str(directory), "state": "locked" if valid else "mismatch",
            "commit": commit, "expected_commit": configuration["commit"], "origin": remote, "dirty": bool(dirty)}


def sync_sources(lock):
    """Скачать/переключить только заданные commits; local tracked edits требуют решения пользователя."""
    (REPOSITORY / "external").mkdir(exist_ok=True)
    for name, configuration in lock["repositories"].items():
        directory = checkout_path(configuration)
        directory.parent.mkdir(parents=True, exist_ok=True)
        if not directory.exists():
            command(["git", "clone", "--no-checkout", configuration["url"], str(directory)])
        origin = command(["git", "remote", "get-url", "origin"], cwd=directory)
        if origin.removesuffix(".git") != configuration["url"].removesuffix(".git"):
            raise RuntimeError(f"{name}: origin не соответствует lock")
        # Новый --no-checkout repo имеет пустой index; сначала проверяем наличие рабочей ветки.
        populated = (directory / ".git" / "index").exists()
        if populated and command(["git", "status", "--porcelain", "--untracked-files=no"], cwd=directory):
            raise RuntimeError(f"{name}: есть tracked edits; sync не перезаписывает исходники")
        exists = subprocess.run(["git", "cat-file", "-e", configuration["commit"] + "^{commit}"], cwd=directory,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0
        if not exists:
            command(["git", "fetch", "origin", configuration["commit"]], cwd=directory)
        command(["git", "checkout", "--detach", configuration["commit"]], cwd=directory)
        state = source_state(name, configuration)
        if state["state"] != "locked":
            raise RuntimeError(f"Checkout {name} не подтверждён: {state}")
        print(json.dumps(state, ensure_ascii=False))


def verify_assets(runtime, *, data_root=None, group=None):
    from soap_adapter.installation import verify_assets as verify
    return verify(runtime, data_root=data_root, manifest=MANIFESTS / "soap-assets.lock.json", group=group)


def verify_model_wheel(wheel: Path, package: str) -> str:
    """Сверить фактическую сборку с точными версиями planner[models] и установки."""
    project = tomllib.loads((REPOSITORY / 'pyproject.toml').read_text())['project']
    models = project['optional-dependencies']['models']
    locked = (MANIFESTS / 'requirements.lock').read_text().splitlines()
    with ZipFile(wheel) as archive:
        entries = [p for p in archive.namelist() if p.endswith('.dist-info/METADATA')]
        if len(entries) != 1:
            raise RuntimeError(f'{package}: требуется один файл METADATA в {wheel.name}')
        metadata = message_from_bytes(archive.read(entries[0]))
    version = metadata.get('Version', '')
    expected = package.replace('-', '_') + '-' + version
    if (metadata.get_all('Name') != [package] or not version or metadata.get_all('Version') != [version]
            or not wheel.name.startswith(expected + '-')
            or entries[0] != expected + '.dist-info/METADATA'):
        raise RuntimeError(f'{package}: {wheel.name} не соответствует METADATA ({metadata["Name"]} {version})')
    for source, requirements in [('planner[models]', models), ('requirements.lock', locked)]:
        pins = [line for line in requirements if line.startswith(package + '==')]
        if pins != [f'{package}=={version}']:
            raise RuntimeError(f'{package}: версия {version} в {wheel.name} не соответствует {source} {pins}')
    return version


def build_gds_wheel(lock):
    """Собрать публичный Python пакет из чистого закреплённого checkout GDS."""
    configuration = lock["repositories"]["gds"]
    if source_state("gds", configuration)["state"] != "locked":
        raise RuntimeError("GDS checkout не соответствует lock")
    source = checkout_path(configuration)
    build_directory = REPOSITORY / "build/dependencies/optimization" / ("gds-" + configuration["commit"]) / "cmake"
    destination = REPOSITORY / "build/wheels"
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gds-wheel-", dir=destination) as produced:
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--verbose", "--no-deps", "--no-build-isolation",
                        "--config-settings=build-dir=" + str(build_directory),
                        "--wheel-dir", produced, str(source)], check=True,
                       env=dict(os.environ, CMAKE_BUILD_PARALLEL_LEVEL=os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")))
        wheels = list(Path(produced).glob("asc_gds-" + configuration["package_version"] + "-*.whl"))
        if not wheels:
            raise RuntimeError("Сборка не создала wheel закреплённой версии GDS")
        for path in wheels:
            verify_model_wheel(path, configuration["package"])
        receipts = [{"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                     "source": configuration, "build": {"parallel_jobs": os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")}} for path in wheels]
        for path in wheels:
            shutil.move(str(path), str(destination / path.name))
    (destination / "receipts.json").write_text(json.dumps(receipts, indent=2) + "\n")
    return receipts


def build_soap_adapter_wheel():
    """Собрать самостоятельный Python API без C++ сборки и научных данных."""
    source = REPOSITORY / 'external/spacecraft/soap_adapter'
    reference = source / 'src/soap_adapter/data/source.json'
    locked = {key: value for key, value in read_lock()['repositories']['soap'].items() if key != 'path'}
    if json.loads(reference.read_text()) != locked:
        raise RuntimeError('Версия SOAP в самостоятельном модуле отличается от source lock')
    destination = REPOSITORY / 'build/wheels'
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='soap-adapter-wheel-', dir=destination) as produced:
        staged = shutil.copytree(source, Path(produced) / source.name,
                                 ignore=shutil.ignore_patterns('build', 'dist', '*.egg-info', '__pycache__', '*.pyc'))
        subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                        '--wheel-dir', produced, str(staged)], check=True)
        wheels = list(Path(produced).glob('asc_soap_adapter-*.whl'))
        if len(wheels) != 1:
            raise RuntimeError('Сборка должна создать ровно один wheel адаптера SOAP')
        verify_model_wheel(wheels[0], 'asc-soap-adapter')
        wheel = wheels[0].replace(destination / wheels[0].name)
    receipt = {'file': wheel.name, 'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest()}
    (destination / 'soap-adapter-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    return receipt


def build_soap(lock, runtime, *, data_root, rebuild=False, prepare_only=False):
    """Передать закреплённый checkout публичному Python API SoapAdapter."""
    from soap_adapter import SoapAdapter
    configuration = lock["repositories"]["soap"]
    if source_state("soap", configuration)["state"] != "locked":
        raise RuntimeError("Сначала синхронизируйте external/spacecraft/soap")
    return SoapAdapter.install(source=checkout_path(configuration), runtime=runtime, data_root=data_root,
        configuration=configuration, source_lock=SOURCE_LOCK,
        assets_lock=MANIFESTS / "soap-assets.lock.json", rebuild=rebuild, prepare_only=prepare_only)


def build_ariadna_wheel(lock):
    """Явная сборка полного внешнего Python-модуля ARIADNA для научного режима."""
    configuration = lock["optional_repositories"]["interferometer_delay_model"]
    if source_state("interferometer_delay_model", configuration)["state"] != "locked":
        raise RuntimeError("Сначала выполните sync --with-science для полного модуля ARIADNA")
    source = checkout_path(configuration)
    recipe = REPOSITORY / "external/astrometry/ariadna"
    destination = REPOSITORY / "build/wheels"
    destination.mkdir(parents=True, exist_ok=True)
    build_directory = REPOSITORY / "build/dependencies/astrometry" / ("ariadna-" + configuration["commit"]) / "cmake"
    with tempfile.TemporaryDirectory(prefix="ariadna-wheel-", dir=destination) as produced:
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--verbose", "--no-deps", "--no-build-isolation",
                        "--config-settings=build-dir=" + str(build_directory),
                        "--config-settings=cmake.define.ARIADNA_SOURCE_DIR=" + str(source),
                        "--wheel-dir", produced, str(recipe)], check=True,
                       env=dict(os.environ, CMAKE_BUILD_PARALLEL_LEVEL=os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")))
        wheels = list(Path(produced).glob("asc_ariadna_runtime-" + configuration["package_version"] + "-*.whl"))
        if len(wheels) != 1:
            raise RuntimeError("Сборка не создала wheel закреплённого Python-модуля ARIADNA")
        wheel = wheels[0]
        receipt = {"file": wheel.name, "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                   "source": configuration, "recipe": {str(p.relative_to(recipe)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(recipe.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}}
        shutil.move(str(wheel), str(destination / wheel.name))
    (destination / "ariadna-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main():
    """status/sync/wheel/soap/verify-assets доступны без ad-hoc путей в /tmp."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "sync", "wheel", "soap-adapter-wheel", "ariadna-wheel", "soap", "relocate-soap", "verify-assets"))
    parser.add_argument("--with-science", action="store_true", help="включить необязательные научные исходники в sync/status")
    default_data = REPOSITORY / 'build/aps'
    if not default_data.exists() and (REPOSITORY/'data/projects').is_dir():
        default_data = REPOSITORY / 'data'
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("MISSION_PLANNER_DATA", default_data)))
    parser.add_argument('--soap-root', type=Path,
                        default=Path(os.environ.get('MISSION_PLANNER_SOAP_ROOT', REPOSITORY / 'external/spacecraft/soap_runtime')),
                        help='Установка SOAP с исходниками/бинарником, вне каталога данных')
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--prepare-only", action="store_true",
                        help="собрать SOAP и библиотеки без Files; сертификация отдельным вызовом soap")
    arguments = parser.parse_args()
    if arguments.prepare_only and arguments.action != "soap":
        parser.error("--prepare-only используется только с soap")
    lock = read_lock()
    if arguments.with_science:
        if arguments.action not in ("sync", "status"):
            parser.error("--with-science используется только с sync/status")
        lock = {**lock, "repositories": {**lock["repositories"], **lock.get("optional_repositories", {})}}
    runtime = arguments.soap_root.resolve()
    if arguments.action in {'soap', 'relocate-soap', 'verify-assets'}:
        if runtime.is_relative_to(arguments.data_root.resolve()):
            parser.error('--soap-root должен находиться вне --data-root')
        from soap_adapter.paths import soap_data_root
        data_root = soap_data_root(arguments.data_root)
    if arguments.action == "status":
        print(json.dumps([source_state(name, value) for name, value in lock["repositories"].items()], ensure_ascii=False, indent=2))
    elif arguments.action == "sync":
        sync_sources(lock)
    elif arguments.action == "verify-assets":
        print(json.dumps(verify_assets(runtime, data_root=data_root), ensure_ascii=False))
    elif arguments.action == "soap":
        print(json.dumps(build_soap(lock, runtime, data_root=data_root, rebuild=arguments.rebuild,
                                    prepare_only=arguments.prepare_only), ensure_ascii=False, indent=2))
    elif arguments.action == 'relocate-soap':
        from soap_adapter import SoapAdapter
        legacy = arguments.data_root.resolve() / 'system/simulators/soap'
        old_root = legacy if (legacy / 'build/soap').is_file() else data_root
        print(json.dumps(SoapAdapter.relocate(old_root=old_root, runtime=runtime, data_root=data_root), indent=2))
    elif arguments.action == "ariadna-wheel":
        print(json.dumps(build_ariadna_wheel(lock), ensure_ascii=False, indent=2))
    elif arguments.action == 'soap-adapter-wheel':
        print(json.dumps(build_soap_adapter_wheel(), ensure_ascii=False, indent=2))
    elif arguments.action == "wheel":
        print(json.dumps(build_gds_wheel(lock), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
