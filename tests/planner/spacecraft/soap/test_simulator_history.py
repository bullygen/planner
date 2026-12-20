from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path

from soap_adapter.simulator import SoapSimulator
from soap_adapter.contracts import SimulationStatus

FAKE_SOAP = r'''#!/usr/bin/env python3
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

assert len(sys.argv) == 1
path = Path(input())
payload = json.loads(path.read_text())
simulation = payload.get("simulation", {})
if "interval" not in simulation:
    print("\x1b[31m#1110_interval Interval not given\x1b[0m", file=sys.stderr)
    raise SystemExit(0)
outputs = payload["filenames"]["output"]
start = datetime.fromisoformat(simulation["start_time"].replace("Z", "+00:00"))
interval = float(simulation["interval"])

def stamp(offset):
    return (start + timedelta(seconds=offset)).replace(tzinfo=None).isoformat(timespec="seconds")

def table(path, columns, rows, terminator="#End of header"):
    header = ["header:", "  variables:"] + [f"    - {name}:" for name in columns]
    Path(path).write_text("\n".join(header + [terminator] + rows) + "\n")

ephemeris = [
    f"{stamp(0)} 1 2 3 4 5 6 1 0 0 0",
]
if interval > 0:
    ephemeris.append(f"{stamp(interval)} 2 3 4 5 6 7 1 0 0 0")
table(outputs["save_path"], [
    "timestamp", "coord_x", "coord_y", "coord_z", "vel_x", "vel_y", "vel_z",
    "quat_w", "quat_x", "quat_y", "quat_z"
], ephemeris)
telemetry = [f"{stamp(0)} 0"]
if interval > 0:
    telemetry.append(f"{stamp(interval)} 0")
table(outputs["telemetry_path"], ["timestamp", "torque_x"], telemetry)
Path(outputs["output_info_path"]).write_text("START_TIME MODE FLAG DURATION ACTUAL_DURATION MOMENTUM FUEL\n")
'''


class FakeLifecycle:
    def __init__(self, root: Path) -> None:
        self.executable = root / "fake-soap"
        self.executable.write_text(FAKE_SOAP, encoding="utf-8")
        self.executable.chmod(0o755)
        self.value = {
            "state": "READY",
            "active": {"release": "v-test", "commit": "a" * 40},
            "previous": None,
        }

    def ensure_ready(self):
        return self.value

    def status(self):
        return self.value

    def rollback(self):
        raise AssertionError("not used")


class SimulatorHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "data/Files").mkdir(parents=True)
        self.simulator = SoapSimulator(
            root=self.root,
            lifecycle=FakeLifecycle(self.root),
            data_root=self.root / 'data')
        self.payload = json.loads(
            (files("soap_adapter") / "examples/spectrr_short.json").read_text()
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_cached_api_uses_real_history(self):
        from soap_adapter import SoapAdapter
        from soap_adapter.cache import CachedSoapSimulator
        adapter = SoapAdapter(CachedSoapSimulator(self.simulator, self.root / 'cache'))
        original = adapter.validate(self.payload, native=False)
        self.assertEqual(adapter.history()[0]['run_id'], original.run_id)
        self.assertEqual(adapter.replay(original.run_id).parent_run_id, original.run_id)
        with self.assertRaisesRegex(ValueError, '2254_SOAP_RUN_ID_INVALID'):
            adapter.replay('bad')

    def test_sequence_reports_missing_step_before_native_launch(self):
        from soap_adapter import SoapAction
        del self.payload['simulation']['step']
        result = self.simulator.run_sequence(self.payload, [SoapAction.stop(0., 1.)])
        self.assertEqual(result.status, SimulationStatus.INPUT_INVALID)
        self.assertIn('1150_step', {issue.code for issue in result.issues})

    def test_cache_miss_prepares_and_validates_once(self):
        from unittest.mock import patch
        from soap_adapter import simulator, cache, payload
        wrapper = cache.CachedSoapSimulator(self.simulator, self.root / 'cache')
        self.payload['simulation']['input_statistics'] = True
        with patch.object(simulator, 'prepare_payload', wraps=payload.prepare_payload) as prepare, \
                patch.object(cache, 'prepare_payload', wraps=payload.prepare_payload) as canonical, \
                patch.object(simulator, 'validate_payload', wraps=payload.validate_payload) as validate:
            result = wrapper.run_sequence(self.payload, [])
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(validate.call_count, 1)
        self.assertEqual(prepare.call_count + canonical.call_count, 1)
        self.assertIn('0525_INTERACTIVE_INPUT_STATISTICS_DISABLED', {issue.code for issue in result.issues})
        prepared = json.loads(Path(result.artifacts['input']).read_text())
        self.assertTrue(all(Path(path).parent == result.run_directory for path in prepared['filenames']['output'].values()))

    def test_conflicting_actions_are_recorded_input_failure(self):
        """Ошибочный кандидат не обрывает цикл поиска более допустимого плана."""
        from soap_adapter import SoapAction
        result = self.simulator.run_sequence(self.payload, [SoapAction.stop(0., 2.), SoapAction.scan(2., 3., [0., 0., 1e-5])])
        self.assertFalse(result.ok)
        self.assertEqual(result.status, SimulationStatus.INPUT_INVALID)
        self.assertEqual(result.issues[0].code, "24")
        stored = next(row for row in self.simulator.list_runs() if row["run_id"] == result.run_id)
        self.assertEqual(stored["status"], "INPUT_INVALID")
        self.assertEqual(stored['execution_mode'], 'uncompiled_actions')
        with self.assertRaisesRegex(ValueError, 'no compiled action payload'):
            self.simulator.rerun(result.run_id)

    def test_native_validation_and_input_error(self) -> None:
        result = self.simulator.validate(self.payload, native=True)
        self.assertTrue(result.ok, result.issues)
        prepared = json.loads(Path(result.artifacts["input"]).read_text())
        self.assertEqual(prepared["simulation"]["interval"], 0.0)

        broken = dict(self.payload)
        broken["simulation"] = dict(self.payload["simulation"])
        broken["simulation"].pop("interval")
        invalid = self.simulator.validate(broken, native=True)
        self.assertEqual(invalid.status, SimulationStatus.INPUT_INVALID)
        self.assertIn("1110_interval", {issue.code for issue in invalid.issues})

    def test_run_history_and_rerun_are_immutable(self) -> None:
        result = self.simulator.run(self.payload, timeout_seconds=5)
        self.assertTrue(result.ok, result.issues)
        self.assertEqual(result.final_state["position_km"], [2.0, 3.0, 4.0])
        original_dir = result.run_directory
        assert original_dir is not None
        original_hashes = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in original_dir.iterdir()
            if path.is_file()
        }

        repeated = self.simulator.rerun(result.run_id)
        self.assertTrue(repeated.ok, repeated.issues)
        self.assertEqual(repeated.parent_run_id, result.run_id)
        self.assertNotEqual(repeated.run_id, result.run_id)
        self.assertEqual(repeated.final_state, result.final_state)
        after_hashes = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in original_dir.iterdir()
            if path.is_file()
        }
        self.assertEqual(after_hashes, original_hashes)
        self.assertGreaterEqual(len(self.simulator.list_runs()), 2)

    def test_parallel_fake_workers_never_share_output_paths(self):
        """Два процесса выводят по две заданные строки; это не физический SOAP."""
        from concurrent.futures import ThreadPoolExecutor
        from copy import deepcopy
        from threading import Barrier
        from unittest.mock import patch
        from soap_adapter.runner import SoapRunner
        barrier = Barrier(2, timeout=3)
        original = SoapRunner.run
        def execute(runner, *args, **kwargs):
            barrier.wait()
            return original(runner, *args, **kwargs)
        shared = self.root / 'shared-output.txt'
        shared.write_text('must remain unchanged')
        payloads = []
        for interval in (1., 2.):
            payload = deepcopy(self.payload)
            payload['simulation']['interval'] = interval
            payload['filenames']['output'] = {key: str(shared) for key in
                                              ('save_path', 'telemetry_path', 'output_info_path')}
            payloads.append(payload)
        before = deepcopy(payloads)
        with patch.object(SoapRunner, 'run', execute), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda value: self.simulator.run(value, timeout_seconds=5), payloads))
        self.assertEqual(payloads, before)
        self.assertEqual(shared.read_text(), 'must remain unchanged')
        self.assertEqual(len({result.run_id for result in results}), 2)
        self.assertEqual(len(self.simulator.list_runs()), 2)
        for result, interval in zip(results, (1., 2.)):
            self.assertTrue(result.ok, result.issues)
            prepared = json.loads(Path(result.artifacts['input']).read_text())
            self.assertEqual(prepared['simulation']['interval'], interval)
            self.assertTrue(all(Path(path).parent == result.run_directory
                                for path in prepared['filenames']['output'].values()))
            self.assertTrue(all((result.run_directory / name).is_file()
                                for name in ('ephemeris.txt', 'telemetry.txt', 'output_info.txt')))

    def repeated_validation(self, *, native):
        result = self.simulator.validate(self.payload, native=native)
        for _ in range(2):
            previous = result
            result = self.simulator.rerun(previous.run_id)
            self.assertTrue(result.ok, result.issues)
            self.assertEqual(result.parent_run_id, previous.run_id)
            saved = json.loads(Path(result.artifacts['result']).read_text())
            self.assertEqual(saved['execution_mode'], 'native_validation' if native else 'structural_validation')
            yield result, saved

    def test_repeated_native_validation_keeps_mode_and_parent_chain(self):
        for result, saved in self.repeated_validation(native=True):
            self.assertEqual(saved['timeout_seconds'], 30.)
            self.assertEqual(json.loads(Path(result.artifacts['input']).read_text())['simulation']['interval'], 0.)

    def test_repeated_structural_validation_never_invokes_native(self):
        from unittest.mock import patch
        with patch.object(self.simulator, '_execute', side_effect=AssertionError('Native must not run')):
            for result, _ in self.repeated_validation(native=False):
                self.assertFalse((result.run_directory / 'ephemeris.txt').exists())

    def test_rerun_requires_intact_input_and_explicit_mode(self):
        for damage in ('input', 'run_id', 'mode'):
            with self.subTest(damage=damage):
                result = self.simulator.validate(self.payload, native=False)
                metadata_path = Path(result.artifacts['result'])
                metadata = json.loads(metadata_path.read_text())
                if damage == 'input':
                    Path(result.artifacts['input']).write_text('{}')
                elif damage == 'run_id': metadata['run_id'] = 'another'
                else: metadata.pop('execution_mode')
                metadata_path.write_text(json.dumps(metadata))
                before = set(self.simulator.history_dir.iterdir())
                with self.assertRaisesRegex(ValueError, 'history'):
                    self.simulator.rerun(result.run_id)
                self.assertEqual(set(self.simulator.history_dir.iterdir()), before)

    def test_validation_and_rerun_cancellation_reap_fake_process(self):
        """Callback останавливает ожидающий процесс после его старта, без физики."""
        import os
        import time
        for operation in ('validate', 'rerun'):
            with self.subTest(operation=operation):
                executable = self.simulator.lifecycle.executable
                executable.write_text(FAKE_SOAP)
                parent = self.simulator.run(self.payload, timeout_seconds=5) if operation == 'rerun' else None
                existing = set(self.simulator.history_dir.glob('*/pid'))
                executable.write_text('#!/usr/bin/env python3\nimport os,time\nfrom pathlib import Path\n'
                                      "Path('pid').write_text(str(os.getpid()))\ntime.sleep(5)\n")
                def cancelled():
                    return bool(set(self.simulator.history_dir.glob('*/pid')) - existing)
                started = time.monotonic()
                result = (self.simulator.validate(self.payload, native=True, cancelled=cancelled)
                          if parent is None else self.simulator.rerun(parent.run_id, cancelled=cancelled))
                self.assertEqual(result.status, SimulationStatus.CANCELLED)
                self.assertLess(time.monotonic() - started, 3.)
                pid = int((result.run_directory / 'pid').read_text())
                with self.assertRaises(ProcessLookupError): os.kill(pid, 0)

    def test_actual_run_passport_records_override_files_parser_and_upstream(self):
        """Только fake executable с двумя заданными строками, не физический SOAP."""
        from planner.storage.local_project_store import file_digest
        override = self.root / 'override.dat'
        override.write_text('external fixture v1')
        self.payload.setdefault('filenames', {}).setdefault('input', {})['fixture_extra'] = str(override)
        result = self.simulator.run(self.payload, timeout_seconds=5)
        self.assertTrue(result.ok, result.issues)
        saved = json.loads(Path(result.artifacts['provenance']).read_text())
        self.assertTrue(saved['inputs_unchanged'])
        self.assertEqual(saved['before'], saved['after'])
        before = saved['before']
        self.assertEqual(before['input_sha256'], file_digest(Path(result.artifacts['input'])))
        self.assertEqual(before['upstream']['commit'], 'a'*40)
        self.assertEqual(before['upstream']['release'], 'v-test')
        self.assertEqual(before['executable_sha256'], file_digest(self.simulator.lifecycle.executable))
        self.assertEqual(before['external_data']['filenames.input.fixture_extra']['sha256'], file_digest(override))
        self.assertTrue({'outputs', 'payload', 'runner', 'issues', 'module'} <= before['adapter']['implementation']['files'].keys())
        self.assertEqual(before['adapter']['version'], SoapSimulator.ADAPTER_VERSION)
        from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
        from types import SimpleNamespace
        twin = SoapTwin(simulator=self.simulator)
        snapshot = SimpleNamespace(config={'soap_payload': self.payload})
        original = twin.model_inputs(snapshot)
        override.write_text('external fixture v2')
        self.assertNotEqual(twin.model_inputs(snapshot), original)

    def test_file_changed_during_fake_run_is_recorded_as_unreproducible(self):
        from unittest.mock import patch
        from soap_adapter.runner import SoapRunner
        override = self.root / 'changing.dat'
        override.write_text('before')
        self.payload.setdefault('filenames', {}).setdefault('input', {})['fixture_extra'] = str(override)
        original = SoapRunner.run
        def run(runner, *args, **kwargs):
            outcome = original(runner, *args, **kwargs)
            override.write_text('after')
            return outcome
        with patch.object(SoapRunner, 'run', run):
            result = self.simulator.run(self.payload, timeout_seconds=5)
        self.assertFalse(result.ok)
        self.assertIn('0953_PROVENANCE_INPUT_CHANGED', {issue.code for issue in result.issues})
        saved = json.loads(Path(result.artifacts['provenance']).read_text())
        self.assertFalse(saved['inputs_unchanged'])
        self.assertNotEqual(saved['before']['external_data'], saved['after']['external_data'])

    def test_sequence_cache_persists_and_invalidates_changed_artifacts_inputs_and_binary(self):
        """I/O fixture: cache не признаёт изменённые output/input/executable прежним запуском."""
        from soap_adapter import SoapAction
        from soap_adapter.cache import CachedSoapSimulator
        from soap_adapter.payload import prepare_payload
        prepared, _ = prepare_payload(self.payload, source_dir=self.root, run_dir=self.root / 'unused',
                                      files_dir=self.root / 'data/Files')
        assets = [*prepared['filenames']['input'].values(),
                  *(prepared.get('geometry', {}).get(k) for k in ('vtk_file', 'hdf5_file', 'vtk_coeffs'))]
        for name in filter(None, assets):
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('explicit synthetic asset for I/O fixture')
        actions = [SoapAction.stop(0., 2.)]
        cache = CachedSoapSimulator(self.simulator, self.root / 'cache')
        first = cache.run_sequence(self.payload, actions)
        self.assertTrue(first.ok, first.issues)
        restarted = CachedSoapSimulator(self.simulator, self.root / 'cache')
        hit = restarted.run_sequence(self.payload, actions)
        self.assertEqual(first.to_dict(), hit.to_dict())
        self.assertTrue(restarted.last_hit)
        Path(first.artifacts['telemetry']).write_text('corrupted output')
        replaced = restarted.run_sequence(self.payload, actions)
        self.assertNotEqual(replaced.run_id, first.run_id)
        self.assertFalse(restarted.last_hit)
        Path(assets[0]).write_text('changed input')
        changed = restarted.run_sequence(self.payload, actions)
        self.assertNotEqual(changed.run_id, replaced.run_id)
        orbit = self.root / 'prescribed.oem'
        orbit.write_text('synthetic fixture orbit')
        self.payload['simulation']['orbit_file'] = str(orbit)
        orbit_first = restarted.run_sequence(self.payload, actions)
        orbit.write_text('changed fixture orbit')
        orbit_changed = restarted.run_sequence(self.payload, actions)
        self.assertNotEqual(orbit_changed.run_id, orbit_first.run_id)
        self.assertFalse(restarted.last_hit)
        with self.simulator.lifecycle.executable.open('a') as stream:
            stream.write('\n# changed executable\n')
        binary = restarted.run_sequence(self.payload, actions)
        self.assertNotEqual(binary.run_id, changed.run_id)
        restarted.enabled = False
        fresh = restarted.run_sequence(self.payload, actions)
        self.assertNotEqual(fresh.run_id, binary.run_id)

    def test_sequence_cache_never_reuses_failed_or_incomplete_record(self):
        from soap_adapter import SoapAction
        from soap_adapter.cache import CachedSoapSimulator
        cache = CachedSoapSimulator(self.simulator, self.root / 'cache')
        invalid = [SoapAction.stop(0., 2.), SoapAction.scan(2., 3., [0., 0., 1e-5])]
        first, second = cache.run_sequence(self.payload, invalid), cache.run_sequence(self.payload, invalid)
        self.assertFalse(first.ok)
        self.assertFalse(second.ok)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertFalse(list(cache.directory.glob('*.json')))
