"""L3: neutral planner envelopes and job budgets at the external SOAP API boundary."""

from soap_adapter import SoapAdapter as NativeSoapAdapter, SoapSimulator
from soap_adapter.contracts import SimulationResult as NativeResult, SimulationStatus as NativeStatus
from soap_adapter.contracts import SimulationIssue as NativeIssue
from soap_adapter.errors import SoapAdapterError

from mission_planner.errors import PlannerError
from mission_planner.ports.runtime_budget import consume_simulator_call
from mission_planner.ports.simulator import SimulatorRequest, SimulationResult, SimulationStatus, SimulationIssue


def _native_result(value):
    if isinstance(value, SimulationResult):
        fields = value.to_dict()
        fields['status'] = NativeStatus(fields['status'])
        fields['issues'] = tuple(NativeIssue(**item) for item in fields['issues'])
        return NativeResult(**fields)
    return value


class _BackendBoundary:
    """Allow injected planner test backends to use the neutral result contract."""

    def __init__(self, backend):
        self.backend = backend

    def __getattr__(self, name):
        method = getattr(self.backend, name)
        if name in {'validate', 'run', 'run_sequence', 'rerun'}:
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

    @property
    def simulator(self):
        if self._simulator is None:
            self._simulator = SoapSimulator(root=self._root, data_root=self._data_root, before_native_call=consume_simulator_call)
        backend = self._simulator
        # Cache delegates calls to its original backend; count actual launches only.
        from soap_adapter.cache import CachedSoapSimulator
        while isinstance(backend, CachedSoapSimulator):
            backend = backend.simulator
        if isinstance(backend, SoapSimulator):
            backend.before_native_call = consume_simulator_call
        return self._simulator

    def _call(self, method, *args, **kwargs):
        try:
            result = getattr(NativeSoapAdapter(_BackendBoundary(self.simulator)), method)(*args, **kwargs)
        except SoapAdapterError as error:
            raise PlannerError(error.code, error.message, **error.details) from error
        if isinstance(result, NativeResult):
            fields = result.to_dict()
            fields['status'] = SimulationStatus(fields['status'])
            fields['issues'] = tuple(SimulationIssue(**item) for item in fields['issues'])
            return SimulationResult(**fields)
        return result

    def run(self, request, *, cancelled=None):
        if isinstance(request, SimulatorRequest):
            request = request.to_dict()
        return self._call('run', request, cancelled=cancelled)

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
    return SimulatorRequest.from_dict(native_request(payload, actions, timeout_seconds=timeout_seconds).to_dict())
