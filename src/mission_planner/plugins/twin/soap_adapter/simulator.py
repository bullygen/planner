"""Public Python API for the isolated SOAP console connector."""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from mission_planner.ports.simulator import (
    SimulationIssue,
    SimulationResult,
    SimulationStatus,
)

from mission_planner.plugins.twin.soap_adapter.actions import SoapAction
from mission_planner.plugins.twin.soap_adapter.issues import WHEEL_NO_PLAN_MARKER
from mission_planner.plugins.twin.soap_adapter.issues import make_issue
from mission_planner.plugins.twin.soap_adapter.issues import parse_soap_issues
from mission_planner.plugins.twin.soap_adapter.issues import status_from_issues
from mission_planner.plugins.twin.soap_adapter.lifecycle import SoapLifecycle
from mission_planner.plugins.twin.soap_adapter.lifecycle import SoapUnavailableError
from mission_planner.plugins.twin.soap_adapter.outputs import inspect_artifacts
from mission_planner.plugins.twin.soap_adapter.payload import load_payload
from mission_planner.plugins.twin.soap_adapter.payload import prepare_payload
from mission_planner.plugins.twin.soap_adapter.payload import validate_payload
from mission_planner.plugins.twin.soap_adapter.payload import with_actions
from mission_planner.plugins.twin.soap_adapter.runner import RunnerOutcome
from mission_planner.plugins.twin.soap_adapter.runner import SoapRunner

_AUTO_UPDATE_LOCK = threading.Lock()
_AUTO_UPDATE_CHECKED: set[Path] = set()


def _json_write(path: Path, value: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


class SoapSimulator:
    """One safe entry point for install, validation, execution and history."""

    simulator_id = "spacecraft.soap"
    ADAPTER_VERSION = '1.0'
    IMPLEMENTATION_FILES = {name: name + '.py' for name in (
        'actions', 'payload', 'outputs', 'output_info', 'issues', 'runner', 'lifecycle', 'orbit_files',
        'provenance', 'installation', 'native_certificates', 'regression_certificates')}
    IMPLEMENTATION_FILES['build_paths'] = 'runtime_paths.cmake'
    IMPLEMENTATION_FILES['status_catalogue'] = 'STATUS_CODES.md'

    def __init__(
        self,
        auto_update: bool = False,
        *,
        root: str | Path | None = None,
        lifecycle: SoapLifecycle | None = None,
    ) -> None:
        self.root = (
            Path(root).expanduser().resolve()
            if root is not None
            else Path(os.environ.get("MISSION_PLANNER_SOAP_ROOT",
                                     str(Path(os.environ.get("MISSION_PLANNER_DATA", "data")) /
                                         "system" / "simulators" / "soap"))).expanduser().resolve()
        )
        self.history_dir = self.root / "history"
        self.history_dir.mkdir(parents=True, exist_ok=True)
        self.lifecycle = lifecycle or SoapLifecycle(self.root)
        if auto_update:
            with _AUTO_UPDATE_LOCK:
                key = self.root.resolve()
                if key not in _AUTO_UPDATE_CHECKED:
                    self.lifecycle.ensure_ready(check_updates=True)
                    _AUTO_UPDATE_CHECKED.add(key)

    def ensure_ready(self, *, force_check: bool = False) -> Mapping[str, Any]:
        state = self.lifecycle.ensure_ready(check_updates=force_check)
        health = SoapRunner(self.lifecycle.executable).healthcheck()
        if not health["ok"]:
            raise SoapUnavailableError("; ".join(health["problems"]))
        return state

    def status(self) -> Mapping[str, Any]:
        state = self.lifecycle.status()
        health = SoapRunner(self.lifecycle.executable).healthcheck()
        return {**state, "runtime": health}

    def rollback(self) -> Mapping[str, Any]:
        return self.lifecycle.rollback()

    def _new_run(self) -> tuple[str, Path]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        run_id = f"{stamp}-{uuid4().hex[:10]}"
        run_dir = self.history_dir / run_id
        run_dir.mkdir(parents=False, exist_ok=False)
        return run_id, run_dir

    def _release_fields(self) -> tuple[str | None, str | None]:
        active = self.lifecycle.status().get("active") or {}
        return active.get("release"), active.get("commit")

    def _save_result(
        self,
        result: SimulationResult,
        *,
        operation: str,
        timeout_seconds: float | None,
        execution_mode: str,
    ) -> SimulationResult:
        run_dir = result.run_directory
        assert run_dir is not None
        record = result.to_dict()
        record["operation"] = operation
        record["timeout_seconds"] = timeout_seconds
        record['execution_mode'] = execution_mode
        from mission_planner.storage.local_project_store import file_digest
        record['input_sha256'] = file_digest(run_dir / 'input.json')
        _json_write(run_dir / "result.json", record)
        return result

    def _local_result(
        self,
        payload: Mapping[str, Any],
        issues: Iterable[SimulationIssue],
        *,
        operation: str,
        parent_run_id: str | None = None,
        execution_mode: str = 'run',
        ok: bool = False,
    ) -> SimulationResult:
        """Записать локальную проверку/ошибку без запуска native процесса."""
        run_id, run_dir = self._new_run()
        _json_write(run_dir / "input.json", dict(payload))
        (run_dir / "stdout.txt").write_text("", encoding="utf-8")
        (run_dir / "stderr.txt").write_text("", encoding="utf-8")
        release, commit = self._release_fields()
        issue_tuple = tuple(issues)
        result = SimulationResult(
            ok=ok,
            status=SimulationStatus.SUCCESS if ok else status_from_issues(issue_tuple) or SimulationStatus.INPUT_INVALID,
            run_id=run_id,
            release=release,
            commit=commit,
            artifacts={
                "run_directory": run_dir.as_posix(),
                "input": (run_dir / "input.json").as_posix(),
                "stdout": (run_dir / "stdout.txt").as_posix(),
                "stderr": (run_dir / "stderr.txt").as_posix(),
                "result": (run_dir / "result.json").as_posix(),
            },
            issues=issue_tuple,
            parent_run_id=parent_run_id,
        )
        return self._save_result(result, operation=operation, timeout_seconds=None, execution_mode=execution_mode)

    def _execute(
        self,
        payload: Mapping[str, Any],
        *,
        source_dir: Path,
        timeout_seconds: float,
        validation_only: bool,
        operation: str,
        parent_run_id: str | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> SimulationResult:
        structural = validate_payload(payload)
        errors = tuple(issue for issue in structural if issue.severity == "error")
        if errors:
            return self._local_result(
                payload,
                structural,
                operation=operation,
                parent_run_id=parent_run_id,
                execution_mode='native_validation' if validation_only else 'run',
            )
        if not validation_only and float(payload["simulation"]["interval"]) <= 0:
            return self._local_result(
                payload,
                (
                    *structural,
                    make_issue(
                        "LOCAL_INTERVAL_ZERO",
                        "simulation.interval must be positive for run()",
                        "Нулевой интервал разрешён только для validate(native=True).",
                    ),
                ),
                operation=operation,
                parent_run_id=parent_run_id,
            )

        self.ensure_ready(force_check=False)
        run_id, run_dir = self._new_run()
        prepared, preparation_issues = prepare_payload(
            payload,
            source_dir=source_dir,
            run_dir=run_dir,
            files_dir=self.root / "Files",
            validation_only=validation_only,
        )
        input_path = run_dir / "input.json"
        _json_write(input_path, prepared)
        from mission_planner.plugins.twin.soap_adapter.provenance import execution_manifest
        provenance_path = run_dir / 'run-provenance.json'
        provenance = {'schema': 'soap-execution-provenance-1.0',
                      'before': execution_manifest(prepared, self, input_path),
                      'after': None, 'inputs_unchanged': None}
        _json_write(provenance_path, provenance)
        runner = SoapRunner(self.lifecycle.executable)
        try:
            outcome = runner.run(
                input_path,
                prepared,
                timeout_seconds=timeout_seconds,
                validation_only=validation_only,
                cancelled=cancelled,
            )
        except Exception as exc:
            outcome = RunnerOutcome(
                exit_code=None,
                stdout=(run_dir / "stdout.txt").read_text(encoding="utf-8", errors="replace")
                if (run_dir / "stdout.txt").is_file()
                else "",
                stderr=str(exc),
                duration_seconds=0.0,
                reason="runner_error",
                command=(str(self.lifecycle.executable), input_path.name),
            )
            (run_dir / "stdout.txt").touch(exist_ok=True)
            (run_dir / "stderr.txt").write_text(str(exc) + "\n", encoding="utf-8")

        effective_exit = (
            0
            if outcome.reason
            in {"artifacts_complete", "wheel_momentum_no_plan", "timeout", "cancelled"}
            else outcome.exit_code
        )
        native_issues = list(
            parse_soap_issues(
                outcome.stdout,
                outcome.stderr,
                exit_code=effective_exit,
                timed_out=outcome.reason == "timeout",
                cancelled=outcome.reason == "cancelled",
            )
        )
        if outcome.reason == "wheel_momentum_no_plan" and not any(
            issue.code == "21" for issue in native_issues
        ):
            native_issues.append(
                make_issue(
                    "21",
                    WHEEL_NO_PLAN_MARKER,
                    "SOAP не может построить допустимый план разгрузки маховиков.",
                )
            )
        provenance['after'] = execution_manifest(prepared, self, input_path)
        provenance['inputs_unchanged'] = provenance['before'] == provenance['after']
        _json_write(provenance_path, provenance)
        if not provenance['inputs_unchanged']:
            native_issues.append(make_issue('PROVENANCE_INPUT_CHANGED',
                'SOAP inputs changed during execution',
                'Входные файлы или установка SOAP изменились во время исполнения.'))
        report = inspect_artifacts(run_dir, prepared, validation_only=validation_only)
        if not validation_only and report.action_outcomes is not None:
            rejected = [row['row_index'] for row in report.action_outcomes['records'] if not row['isObserved']]
            if rejected:
                native_issues.append(make_issue('SOAP_ACTION_NOT_OBSERVED',
                    f'OutputInfo FLAG=0 in rows {rejected}',
                    'SOAP сообщил, что одно или несколько действий не исполнены.'))
        issues = tuple((*structural, *preparation_issues, *native_issues, *report.issues))
        status = status_from_issues(issues)
        ok = status is None and report.complete
        if not ok and status is None:
            status = SimulationStatus.FAILED
        release, commit = self._release_fields()
        artifacts = {
            "run_directory": run_dir.as_posix(),
            "input": input_path.as_posix(),
            "stdout": (run_dir / "stdout.txt").as_posix(),
            "stderr": (run_dir / "stderr.txt").as_posix(),
            "result": (run_dir / "result.json").as_posix(),
            "provenance": provenance_path.as_posix(),
            **report.artifacts,
        }
        if report.action_outcomes is not None:
            outcomes_path = run_dir / 'action_outcomes.json'
            _json_write(outcomes_path, report.action_outcomes)
            artifacts['action_outcomes'] = outcomes_path.as_posix()
        result = SimulationResult(
            ok=ok,
            status=SimulationStatus.SUCCESS if ok else status,
            run_id=run_id,
            release=release,
            commit=commit,
            # Последний доступный отсчёт сохраняется и при отказе/неполном
            # горизонте; он не меняет отрицательные ok/status/issues.
            final_state=report.final_state,
            artifacts=artifacts,
            issues=issues,
            duration_seconds=outcome.duration_seconds,
            exit_code=outcome.exit_code,
            parent_run_id=parent_run_id,
        )
        return self._save_result(
            result,
            operation=operation,
            timeout_seconds=timeout_seconds,
            execution_mode='native_validation' if validation_only else 'run',
        )

    def validate(
        self,
        payload: Mapping[str, Any] | str | Path,
        *,
        native: bool = True,
        cancelled: Callable[[], bool] | None = None,
    ) -> SimulationResult:
        loaded, source_dir = load_payload(payload)
        structural = validate_payload(loaded)
        if not native or any(issue.severity == "error" for issue in structural):
            return self._local_result(loaded, structural, operation='validate',
                execution_mode='native_validation' if native else 'structural_validation',
                ok=not any(issue.severity == 'error' for issue in structural))
        return self._execute(
            loaded,
            source_dir=source_dir,
            timeout_seconds=30.0,
            validation_only=True,
            operation="validate",
            cancelled=cancelled,
        )

    def run(
        self,
        payload: Mapping[str, Any] | str | Path,
        *,
        timeout_seconds: float = 300.0,
        cancelled: Callable[[], bool] | None = None,
    ) -> SimulationResult:
        loaded, source_dir = load_payload(payload)
        return self._execute(
            loaded,
            source_dir=source_dir,
            timeout_seconds=float(timeout_seconds),
            validation_only=False,
            operation="run",
            cancelled=cancelled,
        )

    def run_action(
        self,
        payload: Mapping[str, Any] | str | Path,
        action: SoapAction,
        *,
        timeout_seconds: float = 300.0,
        cancelled: Callable[[], bool] | None = None,
    ) -> SimulationResult:
        loaded, source_dir = load_payload(payload)
        try:
            prepared = with_actions(loaded, (action,))
        except ValueError as error:
            return self._local_result(loaded, [make_issue("LOCAL_ACTION_INVALID", str(error),
                "Последовательность действий не соответствует контракту SOAP.")], operation="run_action", execution_mode='uncompiled_actions')
        return self._execute(
            prepared,
            source_dir=source_dir,
            timeout_seconds=float(timeout_seconds),
            validation_only=False,
            operation="run_action",
            cancelled=cancelled,
        )

    def run_sequence(
        self,
        payload: Mapping[str, Any] | str | Path,
        actions: Iterable[SoapAction],
        *,
        timeout_seconds: float = 300.0,
        cancelled: Callable[[], bool] | None = None,
    ) -> SimulationResult:
        loaded, source_dir = load_payload(payload)
        try:
            prepared = with_actions(loaded, tuple(actions))
        except ValueError as error:
            return self._local_result(loaded, [make_issue("LOCAL_ACTION_INVALID", str(error),
                "Последовательность действий не соответствует контракту SOAP.")], operation="run_sequence", execution_mode='uncompiled_actions')
        return self._execute(
            prepared,
            source_dir=source_dir,
            timeout_seconds=float(timeout_seconds),
            validation_only=False,
            operation="run_sequence",
            cancelled=cancelled,
        )

    def list_runs(self) -> tuple[Mapping[str, Any], ...]:
        records: list[Mapping[str, Any]] = []
        if not self.history_dir.is_dir():
            return ()
        for path in sorted(self.history_dir.iterdir(), reverse=True):
            result = path / "result.json"
            if not result.is_file():
                continue
            try:
                records.append(json.loads(result.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                records.append({"run_id": path.name, "status": "HISTORY_INVALID"})
        return tuple(records)

    def rerun(self, run_id: str, *, cancelled: Callable[[], bool] | None = None) -> SimulationResult:
        """Новый дочерний run того же режима; прошлый input/output не меняется."""
        if not re_full_run_id(run_id):
            raise ValueError("invalid run_id")
        original = (self.history_dir / run_id).resolve()
        if original.parent != self.history_dir.resolve() or not original.is_dir():
            raise KeyError(f"unknown run_id: {run_id}")
        record_path = original / "result.json"
        input_path = original / "input.json"
        if not record_path.is_file() or not input_path.is_file():
            raise ValueError(f"run history is incomplete: {run_id}")
        record = json.loads(record_path.read_text(encoding="utf-8"))
        from mission_planner.storage.local_project_store import file_digest
        if record.get('run_id') != run_id or record.get('input_sha256') != file_digest(input_path):
            raise ValueError('run history input or run_id is inconsistent')
        payload = json.loads(input_path.read_text(encoding="utf-8"))
        mode = record.get('execution_mode')
        if mode == 'uncompiled_actions':
            raise ValueError('run history has no compiled action payload; resubmit the original actions')
        if mode not in ('run', 'native_validation', 'structural_validation'):
            raise ValueError('run history requires an explicit execution_mode')
        if mode == 'structural_validation':
            structural = validate_payload(payload)
            return self._local_result(payload, structural, operation='rerun', parent_run_id=run_id,
                execution_mode=mode, ok=not any(issue.severity == 'error' for issue in structural))
        timeout = float(record.get("timeout_seconds") or 300.0)
        return self._execute(
            deepcopy(payload),
            source_dir=original,
            timeout_seconds=timeout,
            validation_only=mode == 'native_validation',
            operation="rerun",
            parent_run_id=run_id,
            cancelled=cancelled,
        )


def re_full_run_id(value: str) -> bool:
    """Keep history lookup within one generated directory."""

    import re

    return bool(re.fullmatch(r"\d{8}T\d{6}\.\d{6}Z-[0-9a-f]{10}", value))
