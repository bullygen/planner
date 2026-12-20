"""Certified builds from the pinned SOAP checkout and atomic activation."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from soap_adapter.issues import parse_soap_issues
from soap_adapter.outputs import inspect_artifacts
from soap_adapter.payload import load_payload
from soap_adapter.payload import prepare_payload
from soap_adapter.runner import SoapRunner

from soap_adapter.errors import SoapUnavailableError


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    tag: str
    commit: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class SoapBuilder:
    """Build and certify one exact SOAP release inside a staging directory."""

    def __init__(self, root: Path, *, data_root: Path | None = None, cmake_options: tuple[str, ...] = ()) -> None:
        from soap_adapter.paths import separate_roots
        self.root, self.data_root = separate_roots(root, data_root or Path(root) / 'data')
        self.cmake_options = cmake_options

    def _connect_assets(self, source_dir: Path) -> None:
        for name in ("Files", "libs"):
            target = source_dir / name
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.exists():
                shutil.rmtree(target)
            location = self.data_root if name == 'Files' else self.root
            target.symlink_to((location / name).resolve(), target_is_directory=True)

    def _compile(self, source_dir: Path, candidate: Path) -> Path:
        compile_dir = candidate / "cmake-build"
        output_dir = candidate / "build"
        output_dir.mkdir(parents=True, exist_ok=True)
        log_path = output_dir / 'build.log'

        def build_command(arguments, *, timeout):
            # Файл сохраняет вывод и при завершении внешним resource guard.
            with log_path.open('a', encoding='utf-8') as log:
                log.write('\n' + ' '.join(arguments) + '\n')
                log.flush()
                result = subprocess.run(arguments, stdout=log, stderr=subprocess.STDOUT,
                                        check=False, timeout=timeout)
            if result.returncode:
                raise RuntimeError(f'2222_SOAP_BUILD_FAILED: SOAP build failed ({result.returncode}); {log_path}\n' +
                                   log_path.read_text(errors='replace')[-4000:])

        build_command(
            [
                "cmake",
                "-S",
                str(source_dir),
                "-B",
                str(compile_dir),
                "-DCMAKE_BUILD_TYPE=Release",
                "-DSOAP_BUILD_GUI=OFF",
                "-DSOAP_BUILD_TESTS=OFF",
                f"-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES={Path(__file__).with_name('runtime_paths.cmake')}",
                f"-DAPS_SOAP_RUNTIME_ROOT={self.root}",
                f"-DAPS_SOAP_DATA_ROOT={self.data_root}",
                *self.cmake_options,
            ],
            timeout=300,
        )
        build_command(
            ["cmake", "--build", str(compile_dir), "--config", "Release", "--parallel",
             os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "1")],
            timeout=1800,
        )
        executable = compile_dir / "soap"
        if not executable.is_file():
            raise RuntimeError("2223_SOAP_BUILD_OUTPUT_MISSING: CMake completed without producing the SOAP console")
        installed = output_dir / "soap"
        shutil.copy2(executable, installed)
        installed.chmod(installed.stat().st_mode | 0o111)
        # При неудачной native сертификации сохраняем сборку для диагностики.
        # Успешная staging целиком удаляется после атомарной активации.
        return installed

    def _write_input(self, path: Path, payload: Mapping[str, Any]) -> None:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def _certify(self, executable: Path, candidate: Path, reference: dict[str, Any]) -> None:
        example = Path(__file__).parent / "examples" / "spectrr_short.json"
        payload, source_dir = load_payload(example)
        runner = SoapRunner(executable)
        certification = candidate / "certification"
        certification.mkdir()

        zero_dir = certification / "zero_interval"
        zero_dir.mkdir()
        zero, _ = prepare_payload(
            payload,
            source_dir=source_dir,
            run_dir=zero_dir,
            files_dir=self.data_root / "Files",
            validation_only=True,
        )
        zero_input = zero_dir / "input.json"
        self._write_input(zero_input, zero)
        zero_outcome = runner.run(zero_input, zero, timeout_seconds=30, validation_only=True)
        zero_issues = parse_soap_issues(
            zero_outcome.stdout, zero_outcome.stderr, exit_code=zero_outcome.exit_code
        )
        zero_report = inspect_artifacts(zero_dir, zero, validation_only=True)
        if any(issue.severity == "error" for issue in zero_issues) or not zero_report.complete:
            raise RuntimeError(f"2226_SOAP_CERTIFICATE_RUN_FAILED: zero-interval parser certificate failed: {zero_issues + zero_report.issues}")

        missing_interval = deepcopy(zero)
        del missing_interval["simulation"]["interval"]
        hdf_geometry = deepcopy(zero)
        hdf_geometry["geometry"]["hdf5_file"] = "mesh.h5"
        # Certification reads the binary's own diagnostics, including its original spelling.
        for name, invalid, expected in (("missing_interval", missing_interval, "1110_interval"),
                                        ("hdf_geometry", hdf_geometry, "SRP_UNAVAILABLE")):
            invalid_dir = certification / name
            invalid_dir.mkdir()
            invalid["filenames"]["output"] = {
                key: str(invalid_dir / Path(path).name) for key, path in zero["filenames"]["output"].items()
            }
            invalid_input = invalid_dir / "input.json"
            self._write_input(invalid_input, invalid)
            outcome = runner.run(invalid_input, invalid, timeout_seconds=15, validation_only=True)
            issues = parse_soap_issues(outcome.stdout, outcome.stderr, exit_code=outcome.exit_code)
            if not any(issue.code == expected for issue in issues):
                diagnostics = ", ".join(issue.message for issue in issues) or "no diagnostic"
                raise RuntimeError(f"2225_SOAP_CERTIFICATE_DIAGNOSTIC: {name}: expected #{expected}, received {diagnostics}")

        physical_dir = certification / "short_physical"
        physical_dir.mkdir()
        physical_payload = deepcopy(payload)
        physical_payload["simulation"]["interval"] = 3.0
        physical_payload["spacecraft"]["angular_velocity"] = [1e-5, -2e-5, 3e-5]
        physical, _ = prepare_payload(
            physical_payload,
            source_dir=source_dir,
            run_dir=physical_dir,
            files_dir=self.data_root / "Files",
        )
        physical_input = physical_dir / "input.json"
        self._write_input(physical_input, physical)
        physical_outcome = runner.run(physical_input, physical, timeout_seconds=120)
        physical_issues = parse_soap_issues(
            physical_outcome.stdout,
            physical_outcome.stderr,
            exit_code=physical_outcome.exit_code,
        )
        report = inspect_artifacts(physical_dir, physical)
        if any(issue.severity == "error" for issue in physical_issues) or not report.complete:
            raise RuntimeError(
                f"2226_SOAP_CERTIFICATE_RUN_FAILED: short physical certificate failed: {physical_issues + report.issues}"
            )
        from soap_adapter.outputs import parse_table
        native_telemetry = parse_table(physical_dir / "telemetry.txt")
        if not all(f"omega_{axis}" in native_telemetry.columns for axis in "xyz"):
            raise RuntimeError("1227_SOAP_TELEMETRY_VERSION: native velocity certificate: отсутствует угловая скорость SOAP")
        velocities = [native_telemetry.column(f"omega_{axis}") for axis in "xyz"]
        if not any(max(values) - min(values) > 1e-15 for values in velocities):
            raise RuntimeError("2220_SOAP_ANGULAR_VELOCITY_MISMATCH: native velocity certificate: скорость не отражает изменение native momentum")
        # Регрессия v0.2.0: начало не в нуле, subsecond step, несколько stop и
        # свободный хвост после последнего режима. Проверка требует native output.
        from soap_adapter.actions import SoapAction
        from soap_adapter.payload import with_actions
        boundary_dir = certification / "action_boundaries"
        boundary_dir.mkdir()
        boundary_payload = deepcopy(payload)
        boundary_payload["simulation"].update(interval=12.5, step=.5, output_step=1.)
        boundary_payload = with_actions(boundary_payload, [SoapAction.stop(2., 3.), SoapAction.stop(7., 3.)])
        boundary, _ = prepare_payload(boundary_payload, source_dir=source_dir, run_dir=boundary_dir, files_dir=self.data_root / "Files")
        boundary_input = boundary_dir / "input.json"
        self._write_input(boundary_input, boundary)
        boundary_outcome = runner.run(boundary_input, boundary, timeout_seconds=120)
        boundary_issues = parse_soap_issues(boundary_outcome.stdout, boundary_outcome.stderr, exit_code=boundary_outcome.exit_code)
        boundary_report = inspect_artifacts(boundary_dir, boundary)
        if any(issue.severity == "error" for issue in boundary_issues) or not boundary_report.complete:
            raise RuntimeError(f"2226_SOAP_CERTIFICATE_RUN_FAILED: action boundary certificate failed: {boundary_issues + boundary_report.issues}")
        from soap_adapter.native_certificates import certify_scan_velocity
        from soap_adapter.native_certificates import certify_slew_boundary
        from soap_adapter.native_certificates import certify_orbit_grid
        from soap_adapter.native_certificates import certify_propulsion
        from soap_adapter.native_certificates import certify_wheel_inertia
        certify_scan_velocity(executable, payload, source_dir, self.data_root / "Files", certification / "scan_velocity")
        certify_slew_boundary(executable, payload, source_dir, self.data_root / "Files", certification / "hold_slew_hold")
        certify_orbit_grid(executable, payload, source_dir, self.data_root / "Files", certification / "orbit_grid")
        certify_propulsion(executable, payload, source_dir, self.data_root / "Files", certification / "propulsion")
        certify_wheel_inertia(executable, payload, source_dir, self.data_root / "Files", certification / "wheel_inertia")
        from soap_adapter.regression_certificates import certify_regressions
        certify_regressions(executable, candidate / 'source', self.data_root / 'Files',
                            certification / 'regressions', reference, {
                                'short_physical': physical_input,
                                'action_boundaries': boundary_input,
                            })
        # Свидетельства native acceptance сохраняются вместе с build при
        # активации/rollback, а не исчезают после удаления staging.
        shutil.copytree(certification, candidate / "build" / "certification")


class SoapLifecycle:
    """Own the one active and one previous certified SOAP installation."""

    def __init__(
        self,
        root: str | Path,
        *,
        data_root: str | Path | None = None,
    ) -> None:
        from soap_adapter.paths import separate_roots
        self.root, self.data_root = separate_roots(root, data_root or Path(root) / 'data')
        self.status_path = self.root / "status.json"
        self.source = self.root / "source"
        self.build = self.root / "build"
        self.previous = self.root / "previous"
        digest = hashlib.sha256(str(self.root).encode()).hexdigest()[:16]
        self.lock_path = Path(tempfile.gettempdir()) / f"spacecraft-soap-{digest}.lock"

    @property
    def executable(self) -> Path:
        return self.build / "soap"

    def _default_status(self) -> dict[str, Any]:
        return {
            "simulator_id": "spacecraft.soap",
            "state": "NOT_INSTALLED",
            "active": None,
            "previous": None,
            "last_check_at": None,
            "last_update": None,
            "message": "Не установлен исполняемый файл SOAP",
        }

    def status(self) -> dict[str, Any]:
        if not self.status_path.is_file():
            return dict(self._default_status(), code="1838_SOAP_RUNTIME_UNAVAILABLE")
        try:
            value = json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = None
        if not isinstance(value, dict) or any(
                value.get(k) is not None and not isinstance(value[k], dict) for k in ("active", "previous")):
            return dict(self._default_status(), state="STATUS_INVALID", code="2263_SOAP_STATUS_INVALID",
                        message="Повреждены сведения об установке SOAP в status.json")
        active = value.get("active")
        if not active or not self.executable.is_file():
            value.update(state="ACTIVE_MISSING", code="1838_SOAP_RUNTIME_UNAVAILABLE",
                         message="Нет исполняемого файла SOAP или сведений об активной сборке")
        elif active.get("source_policy") not in {"upstream", "adapter-managed"} or active.get("certified") is not True:
            value.update(state="SOURCE_MISMATCH", code="2262_SOAP_SOURCE_RECEIPT_INVALID",
                         message="Не подтверждён источник или сертификация активной сборки SOAP")
        return value

    def _write_status(self, value: Mapping[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.status_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.status_path)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _promote(self, candidate: Path, metadata: Mapping[str, Any]) -> None:
        old = self.status()
        old_active = old.get("active")
        if self.previous.exists():
            shutil.rmtree(self.previous)
        self.previous.mkdir()
        moved_source = False
        moved_build = False
        installed_source = False
        installed_build = False
        value = self._default_status()
        value.update(
            state="READY",
            active=dict(metadata),
            previous=old_active,
            last_check_at=_utc_now(),
            last_update={"status": "UPDATED", "at": _utc_now()},
            message=f"SOAP {metadata['release']} is active and certified",
        )
        try:
            if self.source.exists():
                os.replace(self.source, self.previous / "source")
                moved_source = True
            if self.build.exists():
                os.replace(self.build, self.previous / "build")
                moved_build = True
            os.replace(candidate / "source", self.source)
            installed_source = True
            os.replace(candidate / "build", self.build)
            installed_build = True
            self._refresh_asset_links()
            self._write_status(value)
        except BaseException:
            if installed_source and self.source.exists():
                shutil.rmtree(self.source)
            if installed_build and self.build.exists():
                shutil.rmtree(self.build)
            if moved_source and (self.previous / "source").exists():
                os.replace(self.previous / "source", self.source)
            if moved_build and (self.previous / "build").exists():
                os.replace(self.previous / "build", self.build)
            raise

    def _refresh_asset_links(self) -> None:
        """Source меняет глубину при rollback; ссылки всегда ведут к текущему runtime root."""
        for source in (self.source, self.previous / "source"):
            if not source.is_dir():
                continue
            for name in ("Files", "libs"):
                target = source / name
                if target.is_symlink():
                    target.unlink()
                    location = self.data_root if name == 'Files' else self.root
                    target.symlink_to((location / name).resolve(), target_is_directory=True)

    def ensure_ready(self) -> dict[str, Any]:
        with self._locked():
            current = self.status()
            if "code" in current:
                raise SoapUnavailableError(current["code"], current["message"])
            return current

    def rollback(self) -> dict[str, Any]:
        with self._locked():
            current = self.status()
            active = current.get("active")
            if "code" in current and current["code"] != "1838_SOAP_RUNTIME_UNAVAILABLE":
                raise SoapUnavailableError(current["code"], current["message"])
            previous = current.get("previous")
            previous_source = self.previous / "source"
            previous_build = self.previous / "build"
            if previous and (previous.get("source_policy") not in {"upstream", "adapter-managed"} or previous.get("certified") is not True):
                raise SoapUnavailableError("2262_SOAP_SOURCE_RECEIPT_INVALID", "previous SOAP installation has no upstream source receipt")
            if not active or not previous or not previous_source.is_dir() or not (previous_build / "soap").is_file():
                raise SoapUnavailableError("2252_SOAP_ROLLBACK_UNAVAILABLE", "no previous certified SOAP installation is available")
            swap = self.root / ".rollback-swap"
            shutil.rmtree(swap, ignore_errors=True)
            swap.mkdir()
            current_source_moved = False
            current_build_moved = False
            previous_source_installed = False
            previous_build_installed = False
            try:
                os.replace(self.source, swap / "source")
                current_source_moved = True
                os.replace(self.build, swap / "build")
                current_build_moved = True
                os.replace(previous_source, self.source)
                previous_source_installed = True
                os.replace(previous_build, self.build)
                previous_build_installed = True
                os.replace(swap / "source", previous_source)
                current_source_moved = False
                os.replace(swap / "build", previous_build)
                current_build_moved = False
            except BaseException:
                if previous_source_installed and self.source.exists():
                    os.replace(self.source, previous_source)
                if previous_build_installed and self.build.exists():
                    os.replace(self.build, previous_build)
                if current_source_moved and (swap / "source").exists():
                    os.replace(swap / "source", self.source)
                if current_build_moved and (swap / "build").exists():
                    os.replace(swap / "build", self.build)
                raise
            finally:
                shutil.rmtree(swap, ignore_errors=True)
            now = _utc_now()
            self._refresh_asset_links()
            current.update(
                state="READY",
                active=previous,
                previous=active,
                last_update={"status": "ROLLED_BACK", "at": now},
                message=f"SOAP {previous['release']} is active after rollback",
            )
            self._write_status(current)
            return current
