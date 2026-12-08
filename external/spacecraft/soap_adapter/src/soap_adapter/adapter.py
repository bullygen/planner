"""L3 spacecraft/SVLBI: PDF §10.2 и Training §12 поверх единственного SOAP backend.

Общий envelope не дублирует физическую JSON схему. Lifecycle, подготовка
команд, runner, нормализация ошибок и outputs остаются в SoapSimulator.
Stateful/session/transition операции не объявляются без native поддержки.
"""

from dataclasses import replace
import math

from soap_adapter.errors import SoapAdapterError
from soap_adapter.contracts import SimulatorRequest, SimulationResult
from soap_adapter.actions import SoapAction


class SoapAdapter:
    """Общий request API; backend может быть SoapSimulator или его точным I/O cache."""

    simulator_id = "soap"
    IMPLEMENTATION_FILES = {'request': 'contracts.py', 'actions': 'actions.py',
                            'backend': 'simulator.py', 'cache': 'cache.py'}

    def __init__(self, simulator=None, *, root=None, data_root=None):
        if simulator is not None and (root is not None or data_root is not None):
            raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'Выберите backend либо корень установки')
        self._simulator, self._root = simulator, root
        self._data_root = data_root

    @property
    def simulator(self):
        """Backend создаётся только при обращении к модулю, без установки или сети."""
        if self._simulator is None:
            from soap_adapter.simulator import SoapSimulator
            self._simulator = SoapSimulator(root=self._root, data_root=self._data_root, auto_update=False)
        return self._simulator

    def status(self):
        """Состояние установленного модуля без запуска физического расчёта."""
        return self.simulator.status()

    def validate(self, payload, *, native=True, request_id=None, cancelled=None):
        identity = {} if request_id is None else {'request_id': request_id}
        return self.run(SimulatorRequest(simulator='soap', operation='validate', payload=payload,
            options={'native': native}, **identity), cancelled=cancelled)

    def propagate(self, payload, *, actions=None, timeout_seconds=300., request_id=None, cancelled=None):
        """Исполнить физический запрос; команды выражены в SI единицах SoapAction."""
        options = {'timeout_seconds': timeout_seconds}
        if actions is not None:
            if not isinstance(actions, (list, tuple)):
                raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'actions должен быть последовательностью команд')
            options['actions'] = [{'kind': a.kind, 'start_s': a.start_s, 'duration_s': a.duration_s,
                                  'parameters': dict(a.parameters)} if isinstance(a, SoapAction) else a for a in actions]
        identity = {} if request_id is None else {'request_id': request_id}
        return self.run(SimulatorRequest(simulator='soap', operation='propagate', payload=payload,
            options=options, **identity), cancelled=cancelled)

    def history(self):
        return self.simulator.list_runs()

    def replay(self, run_id, *, cancelled=None):
        """Повторить сохранённый запрос через тот же backend, с новым run ID."""
        return self.simulator.rerun(run_id, cancelled=cancelled)

    def rollback(self):
        return self.simulator.rollback()

    @staticmethod
    def install(*, source, runtime, data_root, configuration, source_lock, assets_lock,
                rebuild=False, prepare_only=False):
        """Явная установка из закреплённого источника; обычный запуск её не вызывает."""
        from soap_adapter.installation import install_from_checkout
        return install_from_checkout(source=source, runtime=runtime, data_root=data_root, configuration=configuration,
            source_lock=source_lock, assets_lock=assets_lock, rebuild=rebuild, prepare_only=prepare_only)

    def ensure_ready(self, *, force_check=False):
        return self.simulator.ensure_ready(force_check=force_check)

    @staticmethod
    def relocate(*, old_root, runtime, data_root):
        from soap_adapter.relocation import relocate_installation
        return relocate_installation(old_root=old_root, runtime=runtime, data_root=data_root)

    def capabilities(self):
        """Только фактические batch возможности; status не запускает физический rollout."""
        return {'contract_version': '1.0', 'simulator': self.simulator_id,
                'operations': ['validate', 'propagate'], 'native_validation': True,
                'commands': ['stop', 'scan', 'slew', 'dump'], 'history': True, 'replay': True,
                'stateful': False, 'checkpoint_restore': False, 'prefix_replay': True,
                'cancellation': True, 'installation': self.simulator.status()}

    def run(self, request, *, cancelled=None):
        """Проверить envelope/options до backend; вернуть нормализованный result с ID запроса."""
        # Одна независимая копия на границе, без to_dict + повторного deepcopy.
        request = (SimulatorRequest(simulator=request.simulator, operation=request.operation,
                    payload=request.payload, options=request.options, contract_version=request.contract_version,
                    request_id=request.request_id) if isinstance(request, SimulatorRequest) else SimulatorRequest.from_dict(request))
        if request.simulator != self.simulator_id:
            raise SoapAdapterError('1201_SIMULATOR_ID_MISMATCH', 'Запрос адресован другому simulator')
        if request.operation not in ('validate', 'propagate'):
            raise SoapAdapterError('1203_SIMULATOR_OPERATION_UNSUPPORTED', 'SOAP поддерживает validate и propagate')
        options = request.options
        allowed = {'native'} if request.operation == 'validate' else {'timeout_seconds', 'actions'}
        if set(options) - allowed:
            raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'Неизвестные options операции SOAP', operation=request.operation)
        if request.operation == 'validate':
            native = options.get('native', True)
            if type(native) is not bool:
                raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'native должен быть boolean')
            result = self.simulator.validate(request.payload, native=native, cancelled=cancelled)
        else:
            timeout = options.get('timeout_seconds', 300.)
            if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
                raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'timeout_seconds должен быть положительным конечным числом')
            if 'actions' in options:
                values = options['actions']
                if not isinstance(values, list):
                    raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'actions должен быть списком команд SOAP')
                try:
                    actions = [SoapAction(**value) for value in values]
                except (TypeError, ValueError, KeyError) as error:
                    raise SoapAdapterError('1204_SIMULATOR_OPTIONS_INVALID', 'Некорректная команда SOAP') from error
                result = self.simulator.run_sequence(request.payload, actions, timeout_seconds=timeout, cancelled=cancelled)
            else:
                result = self.simulator.run(request.payload, timeout_seconds=timeout, cancelled=cancelled)
        if not isinstance(result, SimulationResult):
            raise SoapAdapterError('1207_SIMULATOR_RESULT_INVALID', 'Backend не вернул нормализованный SimulationResult')
        return replace(result, request_id=request.request_id)


def propagation_request(payload, actions, *, timeout_seconds):
    """Только SOAP: сериализовать явные команды без второй модели spacecraft JSON."""
    return SimulatorRequest(simulator='soap', operation='propagate', payload=payload,
        options={'timeout_seconds': timeout_seconds, 'actions': [
            {'kind': item.kind, 'start_s': item.start_s, 'duration_s': item.duration_s,
             'parameters': dict(item.parameters)} for item in actions]})
