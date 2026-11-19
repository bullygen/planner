from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from soap_adapter.outputs import inspect_artifacts, parse_table
from soap_adapter.runner import SoapRunner


def test_fast_native_exit_keeps_error_output_instead_of_broken_pipe(tmp_path, monkeypatch):
    import soap_adapter.runner as module
    executable = tmp_path / 'fast-failure'
    executable.write_text("#!/usr/bin/env python3\nimport sys\nprint('#1110_interval failure', file=sys.stderr)\nsys.exit(7)\n")
    executable.chmod(0o755)
    source = tmp_path / 'input.json'
    source.write_text('{}')
    launch = module.subprocess.Popen

    def exited_before_write(*args, **kwargs):
        process = launch(*args, **kwargs)
        process.wait(timeout=2.)
        return process

    monkeypatch.setattr(module.subprocess, 'Popen', exited_before_write)
    result = SoapRunner(executable).run(source, {}, timeout_seconds=2.)
    assert result.exit_code == 7
    assert result.stderr.strip() == '#1110_interval failure'
    assert result.reason == 'completed'

EPHEMERIS_COLUMNS = (
    "timestamp",
    "coord_x",
    "coord_y",
    "coord_z",
    "vel_x",
    "vel_y",
    "vel_z",
    "quat_w",
    "quat_x",
    "quat_y",
    "quat_z",
)


def write_table(path: Path, columns: tuple[str, ...], rows: list[str], terminator: str) -> None:
    header = ["header:", "\tvariables:"]
    header.extend(f"\t\t- {column}:" for column in columns)
    path.write_text("\n".join((*header, terminator, *rows)) + "\n", encoding="utf-8")


class OutputTests(unittest.TestCase):
    def test_both_header_terminators_and_final_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rows = [
                "2026-1-1T0:0:0 1 2 3 4 5 6 1 0 0 0",
                "2026-1-1T0:0:1 2 3 4 5 6 7 1 0 0 0",
            ]
            write_table(root / "ephemeris.txt", EPHEMERIS_COLUMNS, rows, "#End of header")
            write_table(
                root / "telemetry.txt",
                ("timestamp", "torque_x"),
                ["2026-1-1T0:0:0 0", "2026-1-1T0:0:1 0"],
                "#End of YAML header",
            )
            (root / "output_info.txt").write_text("START_TIME MODE FLAG DURATION ACTUAL_DURATION MOMENTUM FUEL\n", encoding="utf-8")
            report = inspect_artifacts(
                root,
                {
                    "simulation": {
                        "start_time": "2026-01-01T00:00:00",
                        "interval": 1,
                        "step": 1,
                        "output_step": 1,
                    }
                },
            )
            self.assertTrue(report.complete, report.issues)
            self.assertEqual(report.final_state["position_km"], [2.0, 3.0, 4.0])
            self.assertEqual(len(parse_table(root / "ephemeris.txt").rows), 2)

    def test_partial_horizon_is_not_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_table(
                root / "ephemeris.txt",
                EPHEMERIS_COLUMNS,
                ["2026-1-1T0:0:0 1 2 3 4 5 6 1 0 0 0"],
                "#End of header",
            )
            write_table(
                root / "telemetry.txt", ("timestamp", "x"), ["2026-1-1T0:0:0 0"], "#End of header"
            )
            (root / "output_info.txt").write_text("START_TIME MODE FLAG DURATION ACTUAL_DURATION MOMENTUM FUEL\n", encoding="utf-8")
            report = inspect_artifacts(
                root,
                {"simulation": {"start_time": "2026-01-01T00:00:00", "interval": 10, "step": 1}},
            )
            self.assertFalse(report.complete)


class RunnerTests(unittest.TestCase):
    def test_raising_callback_does_not_leave_native_process(self) -> None:
        """BaseException контроллера обходит MSB, но native child всё равно прекращается."""
        import os
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "fake-soap"
            executable.write_text("#!/usr/bin/env python3\nimport os,time\nfrom pathlib import Path\nPath('pid').write_text(str(os.getpid()))\ntime.sleep(30)\n")
            executable.chmod(0o755)
            input_path = root / "input.json"
            input_path.write_text("{}")
            class Interrupted(BaseException):
                pass
            def cancel():
                if (root / "pid").exists():
                    raise Interrupted()
                return False
            with self.assertRaises(Interrupted):
                SoapRunner(executable).run(input_path, {}, timeout_seconds=10, cancelled=cancel)
            with self.assertRaises(ProcessLookupError):
                os.kill(int((root / "pid").read_text()), 0)

    def test_wheel_marker_terminates_process_group_early(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "fake-soap"
            executable.write_text(
                "#!/usr/bin/env python3\n"
                "import time\n"
                "print('NO PLAN FOR COMBINING 3 REACTION WHEELS', flush=True)\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)
            input_path = root / "input.json"
            input_path.write_text(json.dumps({"simulation": {"interval": 1}}), encoding="utf-8")
            started = time.monotonic()
            outcome = SoapRunner(executable).run(input_path, {}, timeout_seconds=10)
            self.assertEqual(outcome.reason, "wheel_momentum_no_plan")
            self.assertLess(time.monotonic() - started, 3)

    def test_cancel_callback_terminates_process_group(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "fake-soap"
            executable.write_text(
                "#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n",
                encoding="utf-8",
            )
            executable.chmod(0o755)
            input_path = root / "input.json"
            input_path.write_text("{}", encoding="utf-8")
            started = time.monotonic()
            outcome = SoapRunner(executable).run(
                input_path,
                {},
                timeout_seconds=10,
                cancelled=lambda: time.monotonic() - started > 0.1,
            )
            self.assertEqual(outcome.reason, "cancelled")
            self.assertLess(time.monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
