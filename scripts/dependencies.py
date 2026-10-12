#!/usr/bin/env python3
"""Внешние Git-зависимости из external/dependency_manifests/sources.lock.json."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
MANIFESTS = REPOSITORY / "external" / "dependency_manifests"
SOURCE_LOCK = MANIFESTS / "sources.lock.json"


def command(arguments, *, cwd=None, env=None):
    """Фиксированный argv, shell=False; ошибки Git/CMake не скрываются."""
    return subprocess.run(arguments, cwd=cwd, env=env, check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def read_lock():
    """Версии хранятся в external/dependency_manifests и проверяются обычным diff."""
    return json.loads(SOURCE_LOCK.read_text())


def source_state(name, configuration):
    """Сравнить checkout, remote origin и exact commit с декларацией зависимостей."""
    directory = REPOSITORY / "external" / name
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
        directory = REPOSITORY / "external" / name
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
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if not exists:
            command(["git", "fetch", "origin", configuration["commit"]], cwd=directory)
        command(["git", "checkout", "--detach", configuration["commit"]], cwd=directory)
        state = source_state(name, configuration)
        if state["state"] != "locked":
            raise RuntimeError(f"Checkout {name} не подтверждён: {state}")
        print(json.dumps(state, ensure_ascii=False))


def verify_assets(runtime, *, group=None):
    """Закреплены только libs; Files — пользовательские входы с фактическими hashes."""
    configuration = json.loads((MANIFESTS / "soap-assets.lock.json").read_text())
    assets = {name: expected for name, expected in configuration["assets"].items()
              if Path(name).parts[0] == "libs" and group in (None, "libs")}
    failed = []
    for relative, expected in assets.items():
        path = runtime / relative
        if not path.is_file() or path.stat().st_size != expected["size_bytes"]:
            failed.append(relative)
            continue
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected["sha256"]:
            failed.append(relative)
    if failed:
        raise RuntimeError(f"Не совпали или отсутствуют библиотеки SOAP: {failed}")
    result = {"verified_assets": len(assets)}
    if group in (None, "Files"):
        from mission_planner.plugins.twin.soap_adapter.payload import DEFAULT_INPUT_FILES
        # Это входы коротких native certificates. Дополнительные модели,
        # орбиты и геометрия нужны лишь тем сценариям, которые их используют.
        missing = ["Files/" + name for name in DEFAULT_INPUT_FILES.values()
                   if not (runtime / "Files" / name).is_file()]
        empty = ["Files/" + name for name in DEFAULT_INPUT_FILES.values()
                 if (runtime / "Files" / name).is_file() and (runtime / "Files" / name).stat().st_size == 0]
        if missing or empty:
            raise RuntimeError(f"Входы SOAP: отсутствуют {missing}; пустые файлы {empty}. "
                               f"Каталог: {runtime / 'Files'}. Скопируйте входы и повторите --finalize-soap.")
        inputs = {}
        for path in sorted((runtime / "Files").rglob("*")):
            if path.is_file():
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                inputs[path.relative_to(runtime).as_posix()] = {"size_bytes": path.stat().st_size, "sha256": digest}
        result.update(verified_assets=len(assets) + len(inputs), input_assets=inputs)
    return result


def install_soap_libraries(runtime):
    """SOFA/CSPICE поставляются pinned checkout SOAP; Files пользователь копирует позже."""
    source = REPOSITORY / "external" / "soap"
    verify_assets(source, group="libs")
    assets = json.loads((MANIFESTS / "soap-assets.lock.json").read_text())["assets"]
    for relative in assets:
        if Path(relative).parts[0] == "libs":
            destination = runtime / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
    (runtime / "Files").mkdir(parents=True, exist_ok=True)


def stage_gds(lock):
    """Exact Git archive + проверяемые patches; upstream checkout не изменяется."""
    configuration = lock["repositories"]["gds"]
    if source_state("gds", configuration)["state"] != "locked":
        raise RuntimeError("GDS checkout не соответствует lock")
    patches = []
    for patch in configuration.get("patches", []):
        path = (REPOSITORY / patch["path"]).resolve()
        if not path.is_relative_to(REPOSITORY) or hashlib.sha256(path.read_bytes()).hexdigest() != patch["sha256"]:
            raise RuntimeError("GDS patch не соответствует sources.lock.json")
        patches.append(path)
    identity = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()[:24]
    directory = REPOSITORY / "build" / "dependencies" / ("gds-" + identity)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "source"
    def hashes(folder):
        return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in folder.rglob("*") if path.is_file() and "__pycache__" not in path.parts}
    with tempfile.TemporaryDirectory(prefix="staged-", dir=directory) as name:
        staged = Path(name)
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "archive", "--format=tar", configuration["commit"]],
                           cwd=REPOSITORY / "external/gds", check=True, stdout=archive)
            archive.seek(0)
            with tarfile.open(fileobj=archive) as contents:
                contents.extractall(staged, filter="data")
        environment = dict(os.environ, GIT_CEILING_DIRECTORIES=str(directory))
        for path in patches:
            for options in (["--check"], []):
                subprocess.run(["git", "apply", *options, str(path)], cwd=staged, env=environment, check=True)
        expected = hashes(staged)
        # Проверяем содержимое заново из Git/patch, но сохраняем timestamps
        # одинакового source: прерванная сборка продолжает готовые object files.
        if not source.exists() or hashes(source) != expected:
            if source.exists():
                shutil.rmtree(source)
            shutil.move(str(staged), str(source))
        (directory / "source-receipt.json").write_text(json.dumps(
            {"configuration": configuration, "files_sha256": expected}, indent=2) + "\n")
    return source


def build_gds_wheel(lock):
    """Собирать именно patched package version; receipt не приписывает lock старым wheels."""
    source = stage_gds(lock)
    destination = REPOSITORY / "build/wheels"
    destination.mkdir(parents=True, exist_ok=True)
    configuration = lock["repositories"]["gds"]
    with tempfile.TemporaryDirectory(prefix="gds-wheel-", dir=destination) as produced:
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--verbose", "--no-deps", "--no-build-isolation",
                        "--config-settings=build-dir=" + str(source.parent / "cmake"),
                        "--config-settings=cmake.define.CMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF",
                        "--wheel-dir", produced, str(source)], check=True,
                       env=dict(os.environ, CMAKE_BUILD_PARALLEL_LEVEL=os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")))
        wheels = list(Path(produced).glob("asc_gds-" + configuration["package_version"] + "-*.whl"))
        if not wheels:
            raise RuntimeError("Сборка не создала wheel закреплённой версии GDS")
        receipts = [{"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                     "source": configuration, "build": {"lto": False, "release_binding_optimization": "-O1_GNU_Clang",
                        "parallel_jobs": os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")}} for path in wheels]
        for path in wheels:
            shutil.move(str(path), str(destination / path.name))
    (destination / "receipts.json").write_text(json.dumps(receipts, indent=2) + "\n")
    return receipts


def build_soap(lock, runtime, *, rebuild=False, prepare_only=False):
    """Собрать SOAP без Files; по отдельному вызову сертифицировать и активировать."""
    from mission_planner.plugins.twin.soap_adapter.lifecycle import ReleaseInfo, SoapBuilder, SoapLifecycle
    from mission_planner.app.job_manager import utc_now

    for name in ("soap", "srp", "highfive", "highs"):
        if source_state(name, lock["repositories"][name])["state"] != "locked":
            raise RuntimeError(f"Сначала синхронизируйте external/{name}")
    soap, srp = lock["repositories"]["soap"], lock["repositories"]["srp"]
    for patch in soap.get("patches", []):
        if hashlib.sha256((REPOSITORY / patch["path"]).read_bytes()).hexdigest() != patch["sha256"]:
            raise RuntimeError("Код native patch не совпадает с sources.lock.json")
    release = ReleaseInfo(tag=soap["tag"], commit=soap["commit"])

    class LockedRelease:
        """Release source возвращает lock, не обращается к latest GitHub release."""

        def latest_stable(self):
            return release

    class LocalBuilder(SoapBuilder):
        """Сборочный адаптер использует upstream без изменения исходников внешнего repo."""

        def prepare(self, selected, candidate):
            from mission_planner.plugins.twin.soap_adapter.native_patches import apply_patches
            from mission_planner.plugins.twin.soap_adapter.regression_certificates import reference_from_checkout
            reference = reference_from_checkout(REPOSITORY / 'external' / 'soap', selected)
            expected = soap['reference_inputs']['test.json']
            if any(reference[key] != expected[key] for key in ('sha256', 'size_bytes')):
                raise RuntimeError('SOAP reference input не соответствует sources.lock.json')
            source = candidate / "source"
            shutil.copytree(REPOSITORY / "external" / "soap", source, ignore=shutil.ignore_patterns(".git"))
            patches = [apply_patches(source)]
            self._connect_assets(source)
            executable = self._compile(source, REPOSITORY / "external" / "srp", candidate)
            return {"release": selected.tag, "commit": selected.commit, "srp_commit": srp["commit"],
                    "installed_at": utc_now(), "certified": False,
                    "binary_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
                    "patches": patches, "reference_input": reference,
                    "highfive_commit": lock["repositories"]["highfive"]["commit"],
                    "highs_commit": lock["repositories"]["highs"]["commit"],
                    "source_lock_sha256": hashlib.sha256(SOURCE_LOCK.read_bytes()).hexdigest(),
                    "assets_lock_sha256": hashlib.sha256((MANIFESTS / "soap-assets.lock.json").read_bytes()).hexdigest()}

    cmake_options = (f"-DFETCHCONTENT_SOURCE_DIR_HIGHFIVE={REPOSITORY / 'external' / 'highfive'}",
                     f"-DFETCHCONTENT_SOURCE_DIR_APS_HIGHS={REPOSITORY / 'external' / 'highs'}",
                     "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",
                     f"-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES={REPOSITORY / 'cmake' / 'soap_runtime_paths.cmake'}",
                     f"-DAPS_SOAP_RUNTIME_ROOT={runtime}")
    lifecycle = SoapLifecycle(runtime, release_source=LockedRelease(), builder=LocalBuilder(runtime, cmake_options=cmake_options))
    wanted_lock = hashlib.sha256(SOURCE_LOCK.read_bytes()).hexdigest()
    wanted_assets = hashlib.sha256((MANIFESTS / "soap-assets.lock.json").read_bytes()).hexdigest()

    def matches(metadata, executable):
        return (metadata.get("source_lock_sha256") == wanted_lock
                and metadata.get("assets_lock_sha256") == wanted_assets
                and executable.is_file()
                and metadata.get("binary_sha256") == hashlib.sha256(executable.read_bytes()).hexdigest())

    # Та же блокировка и атомарная активация, что у обычного lifecycle.
    # Непроверенный бинарник хранится отдельно и не попадает в active.
    with lifecycle._locked():
        install_soap_libraries(runtime)
        inputs = verify_assets(runtime)["input_assets"] if not prepare_only else None
        active = lifecycle.status().get("active") or {}
        candidate = runtime / ".prepared-build" / "candidate"
        metadata_path = candidate / "metadata.json"
        if not rebuild and not candidate.exists() and active.get("certified") and matches(active, lifecycle.executable):
            if prepare_only or active.get("certification_inputs") == inputs:
                return lifecycle.status()
            # Изменение научных данных не требует компиляции. Сертифицируем
            # копию активной сборки, чтобы не менять её при неудачной проверке.
            candidate.mkdir(parents=True)
            shutil.copytree(lifecycle.source, candidate / "source", symlinks=True)
            shutil.copytree(lifecycle.build, candidate / "build", symlinks=True)
            metadata_path.write_text(json.dumps(dict(active, certified=False), ensure_ascii=False, indent=2) + "\n")
        try:
            metadata = json.loads(metadata_path.read_text())
        except (OSError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        if rebuild or not matches(metadata, candidate / "build" / "soap"):
            if candidate.exists():
                shutil.rmtree(candidate)
            candidate.mkdir(parents=True)
            metadata = lifecycle.builder.prepare(release, candidate)
            metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
        if prepare_only:
            return {"state": "AWAITING_INPUTS", "prepared": metadata, "active": active or None,
                    "files_dir": str(runtime / "Files")}
        # Неудачную сертификацию можно повторить, сохранив готовый executable.
        for folder in (candidate / "certification", candidate / "build" / "certification"):
            shutil.rmtree(folder, ignore_errors=True)
        lifecycle.builder._certify(candidate / "build" / "soap", candidate, metadata["reference_input"])
        if verify_assets(runtime)["input_assets"] != inputs:
            raise RuntimeError("Files изменились во время проверки SOAP; завершите копирование и повторите --finalize-soap")
        metadata.update(certified=True, installed_at=utc_now(), certification_inputs=inputs)
        lifecycle._promote(candidate, metadata)
        shutil.rmtree(candidate.parent)
        return lifecycle.status()


def main():
    """status/sync/wheel/soap/verify-assets доступны без ad-hoc путей в /tmp."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "sync", "wheel", "soap", "verify-assets"))
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("MISSION_PLANNER_DATA", REPOSITORY / "data")))
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--prepare-only", action="store_true",
                        help="собрать SOAP и библиотеки без Files; сертификация отдельным вызовом soap")
    arguments = parser.parse_args()
    if arguments.prepare_only and arguments.action != "soap":
        parser.error("--prepare-only используется только с soap")
    lock = read_lock()
    runtime = arguments.data_root.resolve() / "system" / "simulators" / "soap"
    if arguments.action == "status":
        print(json.dumps([source_state(name, value) for name, value in lock["repositories"].items()], ensure_ascii=False, indent=2))
    elif arguments.action == "sync":
        sync_sources(lock)
    elif arguments.action == "verify-assets":
        print(json.dumps(verify_assets(runtime), ensure_ascii=False))
    elif arguments.action == "soap":
        print(json.dumps(build_soap(lock, runtime, rebuild=arguments.rebuild,
                                    prepare_only=arguments.prepare_only), ensure_ascii=False, indent=2))
    elif arguments.action == "wheel":
        print(json.dumps(build_gds_wheel(lock), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
