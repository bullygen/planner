"""Canonical simulator control envelopes; restoration never imports a numerical engine.

The native library's request/result format is an explicit adapter representation.
Projects and process boundaries use these MSB entities with versioned format IDs.
"""

import json
import math
from copy import deepcopy
from typing import Annotated, Literal

from msb_arch import NonEmpty, NonNegative, NotNone, invariant

from planner.domain.models import ArtifactRef, Entity
from planner.errors import PlannerError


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
    request_id: Annotated[str, NotNone(), NonEmpty()]
    """Идентификатор конкретного запроса, сохраняемый в ответе."""
    simulator: Annotated[str, NotNone(), NonEmpty()]
    """ID выбранного установленного адаптера; не Python-путь."""
    operation: Annotated[str, NotNone(), NonEmpty()]
    """Действие из объявленного API симулятора."""
    payload: dict = {}
    """Физический JSON выбранной библиотеки, без интерпретации её типов самим MSB."""
    options: dict = {}
    """Параметры вызова, проверяемые выбранным провайдером."""
    artifacts: dict[str, ArtifactRef] = {}
    """Переносимые исходные файлы с размером и SHA-256."""
    NATIVE_FIELDS = ('contract_version', 'request_id', 'simulator', 'operation', 'payload', 'options')

    @invariant('Нужны конечные JSON-данные симулятора')
    def _request_contract(self):
        return _finite_json([self.payload, self.options])

    @classmethod
    def from_native(cls, value, *, provenance=None, artifacts=None):
        """Adapt the simulator request without invoking or configuring a simulator."""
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
    simulator: Annotated[str, NotNone()]
    """ID фактического производителя ответа."""
    status: Annotated[Literal['SUCCESS', 'INPUT_INVALID', 'INFEASIBLE', 'FAILED', 'TIMEOUT', 'CANCELLED', 'UNKNOWN'], NotNone()]
    """Причина завершения; UNKNOWN и отказ не заменяются физической невыполнимостью."""
    run_id: Annotated[str, NotNone()]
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
    duration_seconds: Annotated[float | None, NonNegative()] = None
    """Измеренное время вызова в секундах; None, если измерения нет."""
    exit_code: int | None = None
    """Код завершения процесса, если процесс запускался и код известен."""
    parent_run_id: str | None = None
    """Ссылка на исходный запуск для продолжения или повторения."""
    request_id: str | None = None
    """Идентификатор исходного запроса; заполняет поставщик при наличии."""
    NATIVE_FIELDS = ('ok', 'status', 'run_id', 'release', 'commit', 'final_state', 'artifacts',
                     'issues', 'duration_seconds', 'exit_code', 'parent_run_id', 'request_id')

    @property
    def ok(self):
        """Успех вычислительного вызова, без заключения о научной приёмке."""
        return self.status == 'SUCCESS'

    @invariant('Результат должен сохранять статус, неизвестные величины и конечные данные')
    def _result_contract(self):
        if (not self.simulator or not self.run_id
                or not _finite_json([self.final_state, self.native_artifacts, self.issues])):
            return False
        if self.duration_seconds is not None and not math.isfinite(self.duration_seconds):
            return False
        return all(set(issue) - {'source_code'} == {'severity', 'code', 'message', 'description'}
                   and all(isinstance(value, str) for value in issue.values()) for issue in self.issues)

    @classmethod
    def from_native(cls, value, *, simulator, provenance=None, artifact_refs=None, state_units=None):
        """Adapt a native result, retaining unknown durations."""
        if (not isinstance(value, dict) or not {'ok', 'status', 'run_id'} <= set(value)
                or set(value) - set(cls.NATIVE_FIELDS)):
            raise PlannerError('SIMULATOR_RESULT_INVALID', 'Некорректные поля результата симулятора')
        data = deepcopy(value)
        if data.pop('ok') is not (data['status'] == 'SUCCESS'):
            raise PlannerError('SIMULATOR_RESULT_INVALID', 'Признак ok не соответствует статусу симулятора')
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


def _restore(value, kind, code):
    """Stored evidence must have the declared MSB type, including after JSON transport."""
    if isinstance(value, kind):
        return value
    if isinstance(value, dict) and value.get('type') == kind.__name__:
        try:
            return kind.from_dict(value)
        except (TypeError, ValueError) as error:
            raise PlannerError(code, f'Повреждён объект {kind.__name__}') from error
    raise PlannerError(code, f'Нужен объект {kind.__name__}')


def simulator_request(value):
    return _restore(value, SimulatorRequestEnvelope, '1206_SIMULATOR_REQUEST_INVALID')


def simulator_result(value):
    return _restore(value, SimulatorResultEnvelope, '1207_SIMULATOR_RESULT_INVALID')


def native_result_view(value, *, store=None, project_id=None):
    """Read the adapter view when a simulation recorded evidence."""
    if value is None:
        return {}
    return simulator_result(value).native_dict(store=store, project_id=project_id, metadata_only=True)
