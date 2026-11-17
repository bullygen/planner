"""Общие сериализуемые контракты MSB, независимые от предметной области."""

from mission_planner.domain.models import *  # noqa: F403
from mission_planner.domain.models import DOMAIN_TYPES as BASE_DOMAIN_TYPES
from mission_planner.domain.data import DataProduct, CandidateSearchResult
from mission_planner.domain.mission import MissionAllocation, MissionProgress
from mission_planner.domain.simulation import SimulatorRequestEnvelope, SimulatorResultEnvelope
from mission_planner.domain.jobs import JobEnvelope

DOMAIN_TYPES = [*BASE_DOMAIN_TYPES, DataProduct, CandidateSearchResult, MissionAllocation, MissionProgress,
                SimulatorRequestEnvelope, SimulatorResultEnvelope, JobEnvelope]
