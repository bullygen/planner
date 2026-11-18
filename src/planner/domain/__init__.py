"""Общие сериализуемые контракты MSB, независимые от предметной области."""

from planner.domain.models import *  # noqa: F403
from planner.domain.models import DOMAIN_TYPES as BASE_DOMAIN_TYPES
from planner.domain.data import DataProduct, CandidateSearchResult
from planner.domain.mission import MissionAllocation, MissionProgress
from planner.domain.simulation import SimulatorRequestEnvelope, SimulatorResultEnvelope
from planner.domain.jobs import JobEnvelope

DOMAIN_TYPES = [*BASE_DOMAIN_TYPES, DataProduct, CandidateSearchResult, MissionAllocation, MissionProgress,
                SimulatorRequestEnvelope, SimulatorResultEnvelope, JobEnvelope]
