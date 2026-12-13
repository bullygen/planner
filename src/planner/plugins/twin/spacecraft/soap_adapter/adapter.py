"""L3: neutral planner envelopes and job budgets at the external SOAP API boundary."""

import json
import mimetypes
import re
from pathlib import Path

from soap_adapter import SoapAdapter as NativeSoapAdapter, SoapSimulator, SoapUnavailableError
from soap_adapter import SimulatorRequest as NativeRequest
from soap_adapter.cache import CachedSoapSimulator
from soap_adapter.contracts import SimulationResult as NativeResult, SimulationStatus as NativeStatus
from soap_adapter.contracts import SimulationIssue as NativeIssue
from soap_adapter.errors import SoapAdapterError

from planner.errors import PlannerError, error_code, error_name
from planner.domain.simulation import simulator_request
from planner.ports.runtime_budget import consume_simulator_call
from planner.ports.simulator import SimulatorRequest, SimulationResult, SimulationStatus, SimulationIssue
from planner.plugins.twin.spacecraft.soap_storage import native_tables
from planner.storage.local_project_store import digest


def soap_issue(item):
    """Сохранить код SOAP рядом с постоянным кодом APS для той же причины."""
    raw = item["code"]
    name = raw
    if raw[:1].isdigit() and error_name(raw) == raw:
        template = re.sub(r"\[[^]]+\]", "_ITEM_", raw.upper())
        name = "SOAP_NATIVE_" + re.sub(r"[^A-Z0-9]+", "_", template).strip("_")
    code = error_code(name)
    return SimulationIssue(**{**item, "code": code, "source_code": raw if raw != code else None})


def _native_result(value):
    if isinstance(value, SimulationResult):
        fields = value.to_dict()
        try:
            fields['status'] = NativeStatus(fields['status'])
        except ValueError as error:
            raise PlannerError('SIMULATOR_STATUS_UNSUPPORTED', 'SOAP backend вернул статус вне контракта своей библиотеки') from error
        for issue in fields['issues']:
            issue['code'] = issue.pop('source_code', issue['code'])
        fields['issues'] = tuple(NativeIssue(**item) for item in fields['issues'])
        return NativeResult(**fields)
    return value


def uncached(backend):
    """Resolve the installation and its input files even through nested caches."""
    while isinstance(backend, CachedSoapSimulator):
        backend = backend.simulator
    return backend


class _BackendBoundary:
    """Bind the project tables before caching and adapt neutral backend results."""

    def __init__(self, backend):
        self.backend = backend

    def __getattr__(self, name):
        method = getattr(self.backend, name)
        if name in {'validate', 'run', 'run_sequence'}:
            root = getattr(uncached(self.backend), 'data_root', None)
            files = root / 'Files' if root is not None else None
            return lambda payload, *a, **kw: _native_result(method(native_tables(payload, files), *a, **kw))
        if name == 'rerun':
            return lambda *args, **kwargs: _native_result(method(*args, **kwargs))
        return method


class SoapAdapter:
    """Planner connector; installation, payload and native execution belong to soap_adapter."""

    simulator_id = 'soap'
    IMPLEMENTATION_FILES = {'request': '../../../../ports/simulator.py'}
    IMPLEMENTATION_PACKAGES = ('asc-soap-adapter',)
    install = staticmethod(NativeSoapAdapter.install)

    def __init__(self, simulator=None, *, root=None, data_root=None):
        if simulator is not None and (root is not None or data_root is not None):
            raise PlannerError('SIMULATOR_OPTIONS_INVALID', 'Выберите backend либо корень установки')
        self._simulator, self._root = simulator, root
        self._data_root = data_root
        self._scratch = None

    @property
    def simulator(self):
        if self._simulator is None:
            data = self._data_root
            if data is None:
                from tempfile import TemporaryDirectory
                from planner.plugins.twin.spacecraft.soap_storage import prepare_files
                self._scratch = TemporaryDirectory(prefix='aps-soap-adapter-')
                data = Path(self._scratch.name)
                prepare_files(None, None, data/'Files', {})
            self._simulator = SoapSimulator(root=self._root, data_root=data, before_native_call=consume_simulator_call)
        # Cache delegates calls to its original backend; count actual launches only.
        backend = uncached(self._simulator)
        if isinstance(backend, SoapSimulator):
            backend.before_native_call = consume_simulator_call
        return self._simulator

    def close(self):
        if self._scratch is not None:
            self._scratch.cleanup()
            self._simulator = self._scratch = None

    def _call(self, method, *args, **kwargs):
        try:
            result = getattr(NativeSoapAdapter(_BackendBoundary(self.simulator)), method)(*args, **kwargs)
        except SoapUnavailableError as error:
            raise PlannerError('SOAP_RUNTIME_UNAVAILABLE',
                               'Проверьте установку SOAP, исполняемый файл и его библиотеки.',
                               reason=str(error)) from error
        except SoapAdapterError as error:
            raise PlannerError(error.code, error.message, **error.details) from error
        if isinstance(result, NativeResult):
            fields = result.to_dict()
            fields['status'] = SimulationStatus(fields['status'])
            fields['issues'] = tuple(soap_issue(item) for item in fields['issues'])
            return SimulationResult(**fields)
        return result

    def run(self, request, *, cancelled=None):
        if isinstance(request, NativeRequest):
            return self._call('run', request, cancelled=cancelled)
        if isinstance(request, SimulatorRequest):
            request = request.to_dict()
        envelope = simulator_request(request)
        return self._call('run', envelope.native_dict(), cancelled=cancelled)

    def capture_result(self, result, *, store=None, project_id=None):
        """Capture the completed native call as MSB data and optional portable output files.

        Only files inside the run's own directory are eligible for copying.
        Original native locators remain diagnostic provenance, never verified
        ArtifactRefs invented for missing files.
        """
        references, evidence = {}, {}
        root = result.run_directory
        if root is not None:
            root = root.resolve()
            for role, filename in result.artifacts.items():
                path = Path(filename).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    continue
                if store is not None:
                    references[role] = store.put_artifact_file(project_id, path, role='simulator-' + role,
                        media_type=mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
                if role == 'provenance' and path.stat().st_size <= 1024 * 1024:
                    try:
                        raw = store.read_artifact(project_id, references[role]) if store is not None else path.read_bytes()
                        receipt = json.loads(raw)
                        if isinstance(receipt, dict):
                            evidence = {'native_receipt': receipt, 'native_receipt_hash': digest(receipt)}
                    except (OSError, ValueError):
                        # Missing evidence stays unavailable. It does not change
                        # the native execution outcome or certify its physics.
                        pass
        return result.to_envelope(simulator=self.simulator_id, artifact_refs=references, provenance=evidence)

    def status(self):
        return self._call('status')

    def capabilities(self):
        return self._call('capabilities')

    def ensure_ready(self, *, force_check=False):
        return self._call('ensure_ready', force_check=force_check)

    def validate(self, payload, **options):
        return self._call('validate', payload, **options)

    def propagate(self, payload, **options):
        return self._call('propagate', payload, **options)

    def history(self):
        return self._call('history')

    def replay(self, run_id, *, cancelled=None):
        return self._call('replay', run_id, cancelled=cancelled)

    def rollback(self):
        return self._call('rollback')


def propagation_request(payload, actions, *, timeout_seconds):
    from soap_adapter.adapter import propagation_request as native_request
    return simulator_request(native_request(payload, actions, timeout_seconds=timeout_seconds).to_dict())
