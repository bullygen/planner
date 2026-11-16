"""Canonical simulator control envelopes; restoration never imports a numerical engine.

The native library's request/result format is an explicit adapter representation.
Projects and process boundaries use these MSB entities with versioned format IDs.
"""

from copy import deepcopy
import json
import math
from typing import Literal

from msb_arch import invariant

from mission_planner.domain.models import ArtifactRef, Entity
from mission_planner.errors import PlannerError


def _finite_json(value):
    """Reject callbacks, nonfinite values and non-JSON objects without building a JSON string."""
    def string_keys(item):
        if isinstance(item, dict):
            return all(isinstance(key, str) and string_keys(child) for key, child in item.items())
        if isinstance(item, (list, tuple)):
            return all(string_keys(child) for child in item)
        return True
    try:
        if not string_keys(value):
            return False
        for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
            pass
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False
    return True


class SimulatorRequestEnvelope(Entity):
    """One canonical request, with provider-owned physical payload and options."""

    format_id: Literal['simulator-request-1.0'] = 'simulator-request-1.0'
    """Версия канонического MSB-формата запроса."""
    contract_version: Literal['1.0'] = '1.0'
    """Версия протокола самостоятельного симулятора."""
    request_id: str
    """Идентификатор конкретного запроса, сохраняемый в ответе."""
    simulator: str
    """ID выбранного установленного адаптера; не Python-путь."""
    operation: str
    """Действие из объявленного API симулятора."""
    payload: dict = {}
    """Физический JSON выбранной библиотеки, без интерпретации её типов самим MSB."""
    options: dict = {}
    """Параметры вызова, проверяемые выбранным провайдером."""
    artifacts: dict[str, ArtifactRef] = {}
    """Переносимые исходные файлы с размером и SHA-256."""
    required_fields = ('request_id', 'simulator', 'operation')
    NATIVE_FIELDS = ('contract_version', 'request_id', 'simulator', 'operation', 'payload', 'options')

    @invariant('Нужны непустые идентификаторы и конечные JSON-данные симулятора')
    def _request_contract(self):
        return (all(isinstance(value, str) and value.strip() for value in
                    (self.request_id, self.simulator, self.operation))
                and _finite_json([self.payload, self.options]))

    @classmethod
    def from_native(cls, value, *, provenance=None, artifacts=None):
        """Migrate the original six-field JSON without invoking or configuring a simulator."""
        if not isinstance(value, dict) or set(value) != set(cls.NATIVE_FIELDS):
            raise PlannerError('SIMULATOR_REQUEST_INVALID', 'Нужны шесть полей simulator request 1.0')
        if value['contract_version'] != '1.0':
            raise PlannerError('SIMULATOR_CONTRACT_UNSUPPORTED', 'Поддерживается simulator contract 1.0')
        try:
            return cls(name='simulator-request-' + value['request_id'], **deepcopy(value),
                       provenance=deepcopy(provenance or {}), artifacts=artifacts or {})
        except (TypeError, ValueError) as error:
            raise PlannerError('SIMULATOR_REQUEST_INVALID', 'Некорректный запрос симулятора') from error

    def native_dict(self):
        """Translate into the native library API; MSB control metadata is not a physical parameter."""
        if self.payload_refs:
            raise PlannerError('SIMULATOR_PAYLOAD_NOT_MATERIALIZED', 'Загрузите данные запроса через planner.materialize')
        return {key: deepcopy(getattr(self, key)) for key in self.NATIVE_FIELDS}


class SimulatorResultEnvelope(Entity):
    """A result retains UNKNOWN/failure and separates verified artifacts from native locators.

    native_artifacts are diagnostic paths reported by the producing library.
    artifact_refs are portable, verified copies. A missing measured duration
    remains None; neither structure nor a successful call certifies physics.
    """

    format_id: Literal['simulator-result-1.0'] = 'simulator-result-1.0'
    """Версия канонического MSB-формата ответа."""
    simulator: str
    """ID фактического производителя ответа."""
    ok: bool
    """Успех вычислительного вызова; не физическая или научная приёмка."""
    status: Literal['SUCCESS', 'INPUT_INVALID', 'INFEASIBLE', 'FAILED', 'TIMEOUT', 'CANCELLED', 'UNKNOWN']
    """Причина завершения; UNKNOWN и отказ не заменяются физической невыполнимостью."""
    run_id: str
    """Идентификатор фактического запуска библиотеки."""
    release: str | None = None
    """Заявленный выпуск библиотеки, если он известен."""
    commit: str | None = None
    """Ревизия производителя, если она известна."""
    final_state: dict = {}
    """Фактические выходные величины, в том числе None для неизвестных значений."""
    state_units: dict[str, str] = {}
    """Единицы, явно объявленные производителем; отсутствующие единицы не угадываются."""
    native_artifacts: dict[str, str] = {}
    """Диагностические пути исходного процесса; сами по себе не переносимые ссылки."""
    artifact_refs: dict[str, ArtifactRef] = {}
    """Проверенные переносимые копии файлов; разрешаются через ProjectStore."""
    issues: list[dict] = []
    """Сообщения с severity, code, message и description из API производителя."""
    duration_seconds: float | None = None
    """Измеренное время вызова в секундах; None, если измерения нет."""
    exit_code: int | None = None
    """Код завершения процесса, если процесс запускался и код известен."""
    parent_run_id: str | None = None
    """Ссылка на исходный запуск для продолжения или повторения."""
    request_id: str | None = None
    """Идентификатор исходного запроса; старые записи могут его не содержать."""
    required_fields = ('simulator', 'ok', 'status', 'run_id')
    NATIVE_FIELDS = ('ok', 'status', 'run_id', 'release', 'commit', 'final_state', 'artifacts',
                     'issues', 'duration_seconds', 'exit_code', 'parent_run_id', 'request_id')

    @invariant('Результат должен сохранять статус, неизвестные величины и конечные данные')
    def _result_contract(self):
        if (not self.simulator or not self.run_id or self.ok != (self.status == 'SUCCESS')
                or not _finite_json([self.final_state, self.native_artifacts, self.issues])):
            return False
        if self.duration_seconds is not None and (not math.isfinite(self.duration_seconds) or self.duration_seconds < 0):
            return False
        return all(set(issue) == {'severity', 'code', 'message', 'description'}
                   and all(isinstance(value, str) for value in issue.values()) for issue in self.issues)

    @classmethod
    def from_native(cls, value, *, simulator, provenance=None, artifact_refs=None, state_units=None):
        """Restore old JSON, retaining its values; absent timing is not replaced with zero."""
        if (not isinstance(value, dict) or not {'ok', 'status', 'run_id'} <= set(value)
                or set(value) - set(cls.NATIVE_FIELDS)):
            raise PlannerError('SIMULATOR_RESULT_INVALID', 'Некорректные поля результата симулятора')
        data = deepcopy(value)
        data['native_artifacts'] = data.pop('artifacts', {})
        try:
            return cls(name='simulator-result-' + data['run_id'], simulator=simulator, **data,
                       provenance=deepcopy(provenance or {}), artifact_refs=artifact_refs or {}, state_units=state_units or {})
        except (TypeError, ValueError) as error:
            raise PlannerError('SIMULATOR_RESULT_INVALID', 'Некорректный результат симулятора') from error

    def native_dict(self, *, store=None, project_id=None, metadata_only=False):
        """Explicit adapter view; a supplied store resolves portable references with integrity checks."""
        if self.payload_refs and not metadata_only:
            raise PlannerError('SIMULATOR_PAYLOAD_NOT_MATERIALIZED', 'Загрузите состояние через planner.materialize')
        paths = deepcopy(self.native_artifacts)
        if store is not None:
            if project_id is None:
                raise PlannerError('SIMULATOR_CONTEXT_REQUIRED', 'Для артефактов нужен проект')
            paths.update({key: str(store.artifact_path(project_id, reference)) for key, reference in self.artifact_refs.items()})
        return {key: deepcopy(getattr(self, key)) for key in self.NATIVE_FIELDS
                if key not in {'artifacts', 'request_id'} and key not in self.payload_refs} | {'artifacts': paths} | (
                    {'request_id': self.request_id} if self.request_id is not None else {})


def simulator_request(value):
    """Read the canonical MSB format or migrate the explicit legacy native request."""
    if isinstance(value, SimulatorRequestEnvelope):
        value = value.to_dict()
    if isinstance(value, dict) and value.get('type') == SimulatorRequestEnvelope.__name__:
        try:
            return SimulatorRequestEnvelope.from_dict(value)
        except (TypeError, ValueError) as error:
            raise PlannerError('SIMULATOR_REQUEST_INVALID', 'Повреждён MSB-запрос симулятора') from error
    return SimulatorRequestEnvelope.from_native(value)


def simulator_result(value, *, simulator=None):
    """Read canonical results and old native records without loading files or scientific code."""
    if isinstance(value, SimulatorResultEnvelope):
        value = value.to_dict()
    if isinstance(value, dict) and value.get('type') == SimulatorResultEnvelope.__name__:
        try:
            return SimulatorResultEnvelope.from_dict(value)
        except (TypeError, ValueError) as error:
            raise PlannerError('SIMULATOR_RESULT_INVALID', 'Повреждён MSB-результат симулятора') from error
    if simulator is None:
        raise PlannerError('SIMULATOR_ID_REQUIRED', 'Для старого результата явно укажите симулятор')
    return SimulatorResultEnvelope.from_native(value, simulator=simulator)


def native_result_view(value, *, store=None, project_id=None):
    """Read saved native evidence in old projects and the canonical MSB envelope.

    Legacy evidence may be partial; it is preserved for the domain checker,
    rather than upgraded into a claim of a successful simulation.
    """
    if isinstance(value, SimulatorResultEnvelope) or (
            isinstance(value, dict) and value.get('type') == SimulatorResultEnvelope.__name__):
        return simulator_result(value).native_dict(store=store, project_id=project_id, metadata_only=True)
    return deepcopy(value) if isinstance(value, dict) else {}
