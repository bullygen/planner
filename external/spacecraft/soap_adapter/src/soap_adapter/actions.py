"""User-facing constructors for SOAP attitude actions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


from soap_adapter.errors import SoapAdapterError


def _finite(value, code, name):
    try:
        if not isinstance(value, bool):
            result = float(value)
            if math.isfinite(result):
                return result
    except (TypeError, ValueError, OverflowError):
        pass
    raise SoapAdapterError(code, f"{name} must be a finite number")


def _finite_vector(values: Sequence[float], length: int, name: str, code: str) -> tuple[float, ...]:
    if not isinstance(values, (str, bytes, Mapping)):
        try:
            result = tuple(_finite(value, code, name) for value in values)
            if len(result) == length:
                return result
        except TypeError:
            pass
    raise SoapAdapterError(code, f"{name} must contain {length} finite numbers")


@dataclass(frozen=True, slots=True)
class SoapAction:
    """One SOAP attitude mode, positioned relative to simulation start."""

    kind: str
    start_s: float
    duration_s: float
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        kind = str(self.kind).lower()
        if kind not in {"stop", "scan", "slew", "dump"}:
            raise SoapAdapterError("0634_LOCAL_ACTION_INVALID", "kind must be stop, scan, slew or dump")
        start = _finite(self.start_s, "2218_SOAP_ACTION_START", "start_s")
        duration = _finite(self.duration_s, "2217_SOAP_ACTION_DURATION", "duration_s")
        if start < 0:
            raise SoapAdapterError("2218_SOAP_ACTION_START", "start_s must be non-negative")
        if duration <= 0 or not math.isfinite(start + duration):
            raise SoapAdapterError("2217_SOAP_ACTION_DURATION", "duration_s must be positive with a finite end_s")
        if not isinstance(self.parameters, Mapping):
            raise SoapAdapterError("0634_LOCAL_ACTION_INVALID", "parameters must be an object")
        parameters = dict(self.parameters)
        if kind == "scan":
            parameters["velocity"] = _finite_vector(
                parameters.get("velocity", ()), 3, "scan velocity, rad/s", "2258_SOAP_SCAN_VELOCITY"
            )
        elif kind == "slew":
            quaternion = _finite_vector(
                parameters.get("quaternion", ()), 4, "slew quaternion", "2261_SOAP_SLEW_QUATERNION"
            )
            norm = math.sqrt(sum(value * value for value in quaternion))
            if abs(norm - 1.0) > 1e-6:
                raise SoapAdapterError("2261_SOAP_SLEW_QUATERNION", "slew quaternion must have unit norm in w,x,y,z order")
            parameters["quaternion"] = quaternion
        elif parameters:
            raise SoapAdapterError("0634_LOCAL_ACTION_INVALID", f"{kind} action does not accept parameters")

        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "start_s", start)
        object.__setattr__(self, "duration_s", duration)
        object.__setattr__(self, "parameters", parameters)

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s

    @classmethod
    def stop(cls, start_s: float, duration_s: float) -> "SoapAction":
        return cls("stop", start_s, duration_s)

    @classmethod
    def scan(
        cls,
        start_s: float,
        duration_s: float,
        velocity: Sequence[float],
    ) -> "SoapAction":
        return cls("scan", start_s, duration_s, {"velocity": velocity})

    @classmethod
    def slew(
        cls,
        start_s: float,
        duration_s: float,
        quaternion: Sequence[float],
    ) -> "SoapAction":
        return cls(
            "slew", start_s, duration_s, {"quaternion": quaternion}
        )

    @classmethod
    def dump(cls, start_s: float, duration_s: float) -> "SoapAction":
        return cls("dump", start_s, duration_s)
