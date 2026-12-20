"""Isolated, timeout-safe execution of the SOAP console binary."""

from __future__ import annotations

import os
import platform
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from soap_adapter.issues import WHEEL_NO_PLAN_MARKER
from soap_adapter.outputs import inspect_artifacts


@dataclass(frozen=True, slots=True)
class RunnerOutcome:
    exit_code: int | None
    stdout: str
    stderr: str
    duration_seconds: float
    reason: str
    command: tuple[str, ...]


class SoapRunner:
    """Run SOAP in its own process group so native failures cannot kill Python."""

    def __init__(self, executable: str | Path, *, before_call: Callable[[], None] | None = None):
        self.executable = Path(executable).expanduser().resolve()
        self.before_call = before_call

    def healthcheck(self) -> dict[str, Any]:
        problems: list[str] = []
        if platform.system() != "Linux" or platform.machine() not in {"x86_64", "AMD64"}:
            problems.append("2249_SOAP_PLATFORM_UNSUPPORTED: SOAP connector supports Linux x86-64")
        if not self.executable.is_file() or not os.access(self.executable, os.X_OK):
            problems.append(f"1838_SOAP_RUNTIME_UNAVAILABLE: SOAP executable is missing: {self.executable}")
        libraries = ""
        is_elf = False
        if not problems:
            try:
                with self.executable.open("rb") as stream:
                    is_elf = stream.read(4) == b"\x7fELF"
            except OSError:
                pass
        if not problems and is_elf and shutil.which("ldd"):
            process = subprocess.run(
                ["ldd", str(self.executable)],
                capture_output=True,
                text=True,
                shell=False,
                check=False,
            )
            libraries = process.stdout + process.stderr
            if process.returncode != 0 or "not found" in libraries:
                problems.append("2253_SOAP_RUNTIME_LIBRARIES: SOAP executable has unresolved shared libraries")
        unresolved = [
            line.strip() for line in libraries.splitlines() if "not found" in line
        ]
        return {
            "ok": not problems,
            "problems": problems,
            "platform": f"{platform.system()} {platform.machine()}",
            "library_check": "passed" if not unresolved else "failed",
            "unresolved_libraries": unresolved,
        }

    def require_ready(self) -> None:
        from soap_adapter.errors import SoapUnavailableError
        problems = self.healthcheck()["problems"]
        if problems:
            code, _, message = "; ".join(problems).partition(": ")
            raise SoapUnavailableError(code, message)

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes], grace_seconds: float = 2.0) -> None:
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    @staticmethod
    def _tail(path: Path) -> str:
        if not path.is_file():
            return ""
        with path.open("rb") as stream:
            size = path.stat().st_size
            stream.seek(max(0, size - 131072))
            return stream.read().decode("utf-8", errors="replace")

    def run(
        self,
        input_path: str | Path,
        payload: Mapping[str, Any],
        *,
        timeout_seconds: float,
        cancelled: Callable[[], bool] | None = None,
        validation_only: bool = False,
        artifact_stable_seconds: float = 0.4,
    ) -> RunnerOutcome:
        self.require_ready()
        input_file = Path(input_path).resolve()
        run_dir = input_file.parent
        stdout_path = run_dir / "stdout.txt"
        stderr_path = run_dir / "stderr.txt"
        # Both supported consoles read one input filename on stdin. In v0.2.3
        # an additional argv element selects the multi-spacecraft list format.
        command = (str(self.executable),)
        started = time.monotonic()
        reason = "completed"
        last_sizes: tuple[int, ...] | None = None
        stable_since: float | None = None

        with stdout_path.open("wb") as stdout_stream, stderr_path.open("wb") as stderr_stream:
            if self.before_call is not None:
                self.before_call()
            process = subprocess.Popen(
                list(command),
                cwd=run_dir,
                stdin=subprocess.PIPE,
                stdout=stdout_stream,
                stderr=stderr_stream,
                shell=False,
                start_new_session=True,
            )
            try:
                assert process.stdin is not None
                try:
                    try:
                        process.stdin.write((input_file.name + "\n").encode("utf-8"))
                    finally:
                        process.stdin.close()
                except BrokenPipeError:
                    # A fast validation failure may exit before consuming stdin.
                    # Preserve its exit status and diagnostic output below.
                    pass

                while process.poll() is None:
                    stdout_stream.flush()
                    stderr_stream.flush()
                    tail = self._tail(stdout_path) + "\n" + self._tail(stderr_path)
                    if WHEEL_NO_PLAN_MARKER in tail:
                        reason = "wheel_momentum_no_plan"
                        self._terminate(process)
                        break
                    if cancelled is not None and cancelled():
                        reason = "cancelled"
                        self._terminate(process)
                        break
                    if time.monotonic() - started > timeout_seconds:
                        reason = "timeout"
                        self._terminate(process)
                        break

                    artifact_paths = (
                        run_dir / "ephemeris.txt",
                        run_dir / "telemetry.txt",
                        run_dir / "output_info.txt",
                    )
                    if all(path.is_file() and path.stat().st_size > 0 for path in artifact_paths):
                        sizes = tuple(path.stat().st_size for path in artifact_paths)
                        now = time.monotonic()
                        if sizes != last_sizes:
                            last_sizes = sizes
                            stable_since = now
                        elif stable_since is not None and now - stable_since >= artifact_stable_seconds:
                            report = inspect_artifacts(
                                run_dir, payload, validation_only=validation_only
                            )
                            if report.complete:
                                reason = "artifacts_complete"
                                self._terminate(process)
                                break
                    time.sleep(0.05)
                exit_code = process.wait()
            finally:
                # JobInterrupted/BaseException из callback не оставляет native child.
                if process.poll() is None:
                    self._terminate(process)
                process.wait()

        stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
        stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
        if WHEEL_NO_PLAN_MARKER in stdout or WHEEL_NO_PLAN_MARKER in stderr:
            reason = "wheel_momentum_no_plan"
        return RunnerOutcome(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=time.monotonic() - started,
            reason=reason,
            command=command,
        )
