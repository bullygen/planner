"""Runtime DTOs for native adapter APIs; canonical persisted data live in domain.simulation."""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol
from uuid import uuid4

from planner.errors import PlannerError


@dataclass(frozen=True, slots=True)
class SimulatorRequest:
    """Общий JSON envelope; физический payload и operations определяет plugin."""

    simulator: str
    operation: str
    payload: Mapping[str, Any]
    options: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = "1.0"
    request_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self):
        """Keep one validator: this adapter DTO delegates its boundary to the canonical MSB format."""
        from planner.domain.simulation import SimulatorRequestEnvelope
        value = SimulatorRequestEnvelope.from_native({key: getattr(self, key)
            for key in SimulatorRequestEnvelope.NATIVE_FIELDS})
        object.__setattr__(self, 'payload', deepcopy(value.payload))
        object.__setattr__(self, 'options', deepcopy(value.options))

    @classmethod
    def from_dict(cls, value):
        """Публичный envelope не принимает пропуски или неизвестные управляющие поля."""
        fields = {"contract_version", "request_id", "simulator", "operation", "payload", "options"}
        if not isinstance(value, dict) or set(value) != fields:
            raise PlannerError("SIMULATOR_REQUEST_INVALID", "Нужны ровно шесть полей simulator request 1.0")
        return cls(**value)

    def to_dict(self):
        return {"contract_version": self.contract_version, "request_id": self.request_id,
                "simulator": self.simulator, "operation": self.operation,
                "payload": deepcopy(self.payload), "options": deepcopy(self.options)}

    def to_envelope(self, *, provenance=None, artifacts=None):
        """Canonical project/worker representation; to_dict remains the native adapter API."""
        from planner.domain.simulation import SimulatorRequestEnvelope
        return SimulatorRequestEnvelope.from_native(self.to_dict(), provenance=provenance, artifacts=artifacts)

    @classmethod
    def from_envelope(cls, value):
        """Adapt a restored MSB request to the existing native Python interface."""
        from planner.domain.simulation import simulator_request
        return cls.from_dict(simulator_request(value).native_dict())


class SimulationStatus(str, Enum):
    """Stable statuses on which callers may branch."""

    SUCCESS = "SUCCESS"
    INPUT_INVALID = "INPUT_INVALID"
    INFEASIBLE = "INFEASIBLE"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class SimulationIssue:
    """One normalized simulator error or warning."""

    severity: str
    code: str
    message: str
    description: str
    source_code: str | None = None

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "description": self.description,
            **({"source_code": self.source_code} if self.source_code is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Result envelope shared by all external simulators."""

    ok: bool
    status: SimulationStatus
    run_id: str
    release: str | None = None
    commit: str | None = None
    final_state: Mapping[str, Any] = field(default_factory=dict)
    artifacts: Mapping[str, str] = field(default_factory=dict)
    issues: tuple[SimulationIssue, ...] = ()
    duration_seconds: float | None = None
    exit_code: int | None = None
    parent_run_id: str | None = None
    request_id: str | None = None

    @property
    def run_directory(self) -> Path | None:
        value = self.artifacts.get("run_directory")
        return Path(value) if value else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status.value,
            "run_id": self.run_id,
            "release": self.release,
            "commit": self.commit,
            "final_state": dict(self.final_state),
            "artifacts": dict(self.artifacts),
            "issues": [issue.to_dict() for issue in self.issues],
            "duration_seconds": self.duration_seconds,
            "exit_code": self.exit_code,
            "parent_run_id": self.parent_run_id,
            **({"request_id": self.request_id} if self.request_id is not None else {}),
        }

    def to_envelope(self, *, simulator, provenance=None, artifact_refs=None, state_units=None):
        """Canonical persisted result; no files are opened and no measurements are invented."""
        from planner.domain.simulation import SimulatorResultEnvelope
        return SimulatorResultEnvelope.from_native(self.to_dict(), simulator=simulator, provenance=provenance,
            artifact_refs=artifact_refs, state_units=state_units)

    @classmethod
    def from_envelope(cls, value, *, simulator=None, store=None, project_id=None):
        """Translate an MSB result to the native adapter interface, optionally resolving CAS files."""
        from planner.domain.simulation import simulator_result
        fields = simulator_result(value, simulator=simulator).native_dict(store=store, project_id=project_id)
        fields['status'] = SimulationStatus(fields['status'])
        fields['issues'] = tuple(SimulationIssue(**issue) for issue in fields['issues'])
        return cls(**fields)


class SimulatorAdapter(Protocol):
    """Публичная граница приложения: никакой физической схемы или native API."""

    simulator_id: str

    def ensure_ready(self, *, force_check: bool = False) -> Mapping[str, Any]: ...

    def capabilities(self) -> Mapping[str, Any]: ...

    def run(self, request: SimulatorRequest | Mapping[str, Any], *,
            cancelled: Callable[[], bool] | None = None) -> SimulationResult: ...
