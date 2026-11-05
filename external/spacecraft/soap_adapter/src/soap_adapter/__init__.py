"""SOAP spacecraft simulator connector."""

from soap_adapter.contracts import (
    SimulationIssue as SoapIssue,
)
from soap_adapter.contracts import (
    SimulationResult,
    SimulationStatus,
)

from soap_adapter.actions import SoapAction
from soap_adapter.lifecycle import SoapUnavailableError
from soap_adapter.simulator import SoapSimulator
from soap_adapter.adapter import SoapAdapter
from soap_adapter.contracts import SimulatorRequest
from soap_adapter.errors import SoapAdapterError

__all__ = [
    "SimulationResult",
    "SimulationStatus",
    "SoapAction",
    "SoapAdapter",
    "SoapIssue",
    "SoapSimulator",
    "SoapUnavailableError",
    "SimulatorRequest",
    "SoapAdapterError",
]
