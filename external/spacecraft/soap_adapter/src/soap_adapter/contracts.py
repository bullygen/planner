"""Serializable request and result contract of the standalone SOAP module."""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from enum import Enum
import json
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol
from uuid import uuid4

from soap_adapter.errors import SoapAdapterError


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
        if self.contract_version != "1.0":
            raise SoapAdapterError("1200_SIMULATOR_CONTRACT_UNSUPPORTED", "Поддерживается simulator contract 1.0")
        if (any(not isinstance(value, str) or not value.strip() for value in (self.simulator, self.operation, self.request_id))
                or not isinstance(self.payload, dict) or not isinstance(self.options, dict)):
            raise SoapAdapterError("1206_SIMULATOR_REQUEST_INVALID", "Нужны simulator, operation, request_id и JSON объекты payload/options")
        try:
            # Не создавать большую JSON строку ради проверки конечности payload.
            for _ in json.JSONEncoder(allow_nan=False).iterencode([self.payload, self.options]):
                pass
        except (TypeError, ValueError, OverflowError) as error:
            raise SoapAdapterError("1206_SIMULATOR_REQUEST_INVALID", "Payload/options должны быть конечными JSON данными") from error
        object.__setattr__(self, "payload", deepcopy(self.payload))
        object.__setattr__(self, "options", deepcopy(self.options))

    @classmethod
    def from_dict(cls, value):
        """Публичный envelope не принимает пропуски или неизвестные управляющие поля."""
        fields = {"contract_version", "request_id", "simulator", "operation", "payload", "options"}
        if not isinstance(value, dict) or set(value) != fields:
            raise SoapAdapterError("1206_SIMULATOR_REQUEST_INVALID", "Нужны ровно шесть полей simulator request 1.0")
        return cls(**value)

    def to_dict(self):
        return {"contract_version": self.contract_version, "request_id": self.request_id,
                "simulator": self.simulator, "operation": self.operation,
                "payload": deepcopy(self.payload), "options": deepcopy(self.options)}


class SimulationStatus(str, Enum):
    """Stable statuses on which callers may branch."""

    SUCCESS = "SUCCESS"
    INPUT_INVALID = "INPUT_INVALID"
    INFEASIBLE = "INFEASIBLE"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class SimulationIssue:
    """One normalized simulator error or warning."""

    severity: str
    code: str
    message: str
    description: str

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "description": self.description,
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
    duration_seconds: float = 0.0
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

