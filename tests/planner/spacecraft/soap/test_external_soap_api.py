"""Independent wheel API and the planner's native-call budget boundary."""

from pathlib import Path
import subprocess
import sys


def test_installed_soap_api_does_not_import_planner(tmp_path):
    script = r'''
import importlib.abc, sys
class NoPlanner(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'planner' or fullname.startswith('planner.'):
            raise AssertionError('Standalone API imported the planner: ' + fullname)
sys.meta_path.insert(0, NoPlanner())
from soap_adapter import SoapAdapter, SimulationStatus, SoapAdapterError
api = SoapAdapter(root=sys.argv[1], data_root=sys.argv[1] + '-data')
result = api.validate({}, native=False, request_id='standalone')
assert result.status == SimulationStatus.INPUT_INVALID and result.request_id == 'standalone'
assert result.issues and not result.ok
assert api.history()[0]['run_id'] == result.run_id
try:
    api.propagate({}, actions='invalid')
except SoapAdapterError as error:
    assert error.code == '1204_SIMULATOR_OPTIONS_INVALID'
else:
    raise AssertionError('Invalid actions accepted')
assert not any(n == 'planner' or n.startswith('planner.') for n in sys.modules)
'''
    subprocess.run([sys.executable, '-I', '-c', script, str(tmp_path / 'runtime')],
                   check=True, cwd=tmp_path, timeout=10)


def test_planner_counts_and_can_refuse_each_native_launch(tmp_path, monkeypatch):
    from tests.planner.spacecraft.soap.test_simulator_history import FakeLifecycle
    from tests.planner.spacecraft.soap.test_soap_execution_contract import payload
    from soap_adapter import SoapSimulator
    from planner.plugins.twin.spacecraft.soap_adapter import adapter as boundary
    (tmp_path / 'data/Files').mkdir(parents=True)
    api = boundary.SoapAdapter(SoapSimulator(root=tmp_path, lifecycle=FakeLifecycle(tmp_path), data_root=(tmp_path) / 'data'))
    calls = []
    monkeypatch.setattr(boundary, 'consume_simulator_call', lambda: calls.append('native'))
    assert api.validate(payload()).ok
    assert api.propagate(payload(), timeout_seconds=3).ok
    assert calls == ['native', 'native']
    assert api.validate(payload(), native=False).ok
    assert calls == ['native', 'native']
    def refused():
        raise RuntimeError('native budget exhausted')
    monkeypatch.setattr(boundary, 'consume_simulator_call', refused)
    rejected = api.propagate(payload(), timeout_seconds=3)
    assert not rejected.ok
    assert 'native budget exhausted' in Path(rejected.native_artifacts['stderr']).read_text()
    assert not (Path(rejected.native_artifacts['run_directory']) / 'ephemeris.txt').exists()


def test_standalone_source_has_no_application_imports():
    import ast
    root = Path(__file__).resolve().parents[4] / 'external/spacecraft/soap_adapter/src/soap_adapter'
    for path in root.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text())):
            modules = [node.module] if isinstance(node, ast.ImportFrom) else (
                [entry.name for entry in node.names] if isinstance(node, ast.Import) else [])
            assert all(not name or not name.startswith('planner') for name in modules), path
