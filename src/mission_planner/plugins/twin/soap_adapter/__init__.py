"""SOAP spacecraft simulator connector."""

from mission_planner.ports.simulator import (
    SimulationIssue as SoapIssue,
)
from mission_planner.ports.simulator import (
    SimulationResult,
    SimulationStatus,
)

from mission_planner.plugins.twin.soap_adapter.actions import SoapAction
from mission_planner.plugins.twin.soap_adapter.lifecycle import SoapUnavailableError
from mission_planner.plugins.twin.soap_adapter.simulator import SoapSimulator
from mission_planner.plugins.twin.soap_adapter.adapter import SoapAdapter

__all__ = [
    "SimulationResult",
    "SimulationStatus",
    "SoapAction",
    "SoapAdapter",
    "SoapIssue",
    "SoapSimulator",
    "SoapUnavailableError",
]
