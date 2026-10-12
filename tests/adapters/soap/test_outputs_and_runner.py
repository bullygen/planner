from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from mission_planner.plugins.twin.soap_adapter.outputs import inspect_artifacts, parse_table
from mission_planner.plugins.twin.soap_adapter.runner import SoapRunner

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
