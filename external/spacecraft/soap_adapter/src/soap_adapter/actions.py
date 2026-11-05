"""User-facing constructors for SOAP attitude actions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


def _finite_vector(values: Sequence[float], length: int, name: str) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if len(result) != length or not all(math.isfinite(value) for value in result):
        raise ValueError(f"{name} must contain {length} finite numbers")
    return result


@dataclass(frozen=True, slots=True)
class SoapAction:
    """One SOAP attitude mode, positioned relative to simulation start."""

    kind: str
    start_s: float
    duration_s: float
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        kind = str(self.kind).lower()
        start = float(self.start_s)
        duration = float(self.duration_s)
        if kind not in {"stop", "scan", "slew", "dump"}:
            raise ValueError("kind must be stop, scan, slew or dump")
        if not math.isfinite(start) or start < 0:
            raise ValueError("start_s must be finite and non-negative")
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("duration_s must be finite and positive")

        parameters = dict(self.parameters)
        if kind == "scan":
            parameters["velocity"] = _finite_vector(
                parameters.get("velocity", ()), 3, "scan velocity"
            )
        elif kind == "slew":
            quaternion = _finite_vector(
                parameters.get("quaternion", ()), 4, "slew quaternion"
            )
            norm = math.sqrt(sum(value * value for value in quaternion))
            if abs(norm - 1.0) > 1e-6:
                raise ValueError("slew quaternion must have unit norm in w,x,y,z order")
            parameters["quaternion"] = quaternion
        elif parameters:
            raise ValueError(f"{kind} action does not accept parameters")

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
        return cls("scan", start_s, duration_s, {"velocity": tuple(velocity)})

    @classmethod
    def slew(
        cls,
        start_s: float,
        duration_s: float,
        quaternion: Sequence[float],
    ) -> "SoapAction":
        return cls(
            "slew", start_s, duration_s, {"quaternion": tuple(quaternion)}
        )

    @classmethod
    def dump(cls, start_s: float, duration_s: float) -> "SoapAction":
        return cls("dump", start_s, duration_s)
