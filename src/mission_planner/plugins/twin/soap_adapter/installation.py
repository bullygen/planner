"""Установка C++ SOAP принадлежит Python-адаптеру; приложение передаёт источник и входы."""

import hashlib
import json
import shutil
from pathlib import Path


def verify_assets(runtime, *, manifest, group=None):
    """Закреплены только libs; Files — пользовательские входы с фактическими hashes."""
    configuration = json.loads(manifest.read_text())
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


def install_soap_libraries(runtime, *, source, manifest):
    """SOFA/CSPICE поставляются pinned checkout SOAP; Files пользователь копирует позже."""
    verify_assets(source, manifest=manifest, group="libs")
    assets = json.loads(manifest.read_text())["assets"]
    for relative in assets:
        if Path(relative).parts[0] == "libs":
            destination = runtime / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
    (runtime / "Files").mkdir(parents=True, exist_ok=True)


def install_from_checkout(*, source, runtime, configuration, source_lock, assets_lock,
                          rebuild=False, prepare_only=False):
    """Подготовить и активировать SOAP через единый Python API адаптера."""
    from mission_planner.plugins.twin.soap_adapter.lifecycle import ReleaseInfo, SoapBuilder, SoapLifecycle, _utc_now
    source, runtime = Path(source), Path(runtime)
    soap = configuration
    checkout = source
    release = ReleaseInfo(tag=soap["tag"], commit=soap["commit"])

    class LockedRelease:
        """Release source возвращает lock, не обращается к latest GitHub release."""

        def latest_stable(self):
            return release

    class LocalBuilder(SoapBuilder):
        """Сборочный адаптер использует upstream без изменения исходников внешнего repo."""

        def prepare(self, selected, candidate):
            from mission_planner.plugins.twin.soap_adapter.regression_certificates import reference_from_checkout
            reference = reference_from_checkout(checkout, selected)
            expected = soap['reference_inputs']['test.json']
            if any(reference[key] != expected[key] for key in ('sha256', 'size_bytes')):
                raise RuntimeError('SOAP reference input не соответствует sources.lock.json')
            source = candidate / "source"
            shutil.copytree(checkout, source, ignore=shutil.ignore_patterns(".git"))
            self._connect_assets(source)
            executable = self._compile(source, candidate)
            return {"release": selected.tag, "commit": selected.commit,
                    "source_policy": "upstream",
                    "installed_at": _utc_now(), "certified": False,
                    "binary_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
                    "reference_input": reference,
                    "source_lock_sha256": hashlib.sha256(source_lock.read_bytes()).hexdigest(),
                    "assets_lock_sha256": hashlib.sha256(assets_lock.read_bytes()).hexdigest()}

    lifecycle = SoapLifecycle(runtime, release_source=LockedRelease(), builder=LocalBuilder(runtime))
    wanted_lock = hashlib.sha256(source_lock.read_bytes()).hexdigest()
    wanted_assets = hashlib.sha256(assets_lock.read_bytes()).hexdigest()

    def matches(metadata, executable):
        return (metadata.get("source_lock_sha256") == wanted_lock
                and metadata.get("assets_lock_sha256") == wanted_assets
                and executable.is_file()
                and metadata.get("binary_sha256") == hashlib.sha256(executable.read_bytes()).hexdigest())

    # Та же блокировка и атомарная активация, что у обычного lifecycle.
    # Непроверенный бинарник хранится отдельно и не попадает в active.
    with lifecycle._locked():
        install_soap_libraries(runtime, source=checkout, manifest=assets_lock)
        inputs = verify_assets(runtime, manifest=assets_lock)["input_assets"] if not prepare_only else None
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
        if verify_assets(runtime, manifest=assets_lock)["input_assets"] != inputs:
            raise RuntimeError("Files изменились во время проверки SOAP; завершите копирование и повторите --finalize-soap")
        metadata.update(certified=True, installed_at=_utc_now(), certification_inputs=inputs)
        lifecycle._promote(candidate, metadata)
        shutil.rmtree(candidate.parent)
        return lifecycle.status()
