"""Небольшой Python API подключения вычислений без собственного класса движка."""
from typing import TYPE_CHECKING

from planner.ports import ApplicationPlugin, SystemInputAdapter
from planner.runtime.engines.functional_modules import Module, notebook_plugins, plugin
from planner.operations.workflow import PlannerOperation
from planner.runtime.runs.cache import EvaluationCache
from planner.plugins.training.core.evaluation import evaluate_plan
from planner.plugins.training.core.external import verified_model
from planner.plugins.training.core.storage import publish_json
from planner.ports.operation import OperationDescriptor, object_schema
from planner.ports.tasks import project_task
from planner.ports.execution.context import EngineContext, EngineFactory

if TYPE_CHECKING:
    from planner.plugins.scheduler.optimization.oracle import GdsOracleAdapter, OracleDecision

__all__ = ['ApplicationPlugin', 'EngineContext', 'EngineFactory', 'EvaluationCache', 'GdsOracleAdapter', 'Module', 'OperationDescriptor', 'OracleDecision',
           'PlannerOperation', 'project_task', 'SystemInputAdapter', 'notebook_plugins', 'object_schema', 'plugin',
           'evaluate_plan', 'verified_model', 'publish_json']


def __getattr__(name):
    if name in {'GdsOracleAdapter', 'OracleDecision'}:
        from planner.runtime.engines.dependencies import require_module
        require_module('gds', extra='models')
        from planner.plugins.scheduler.optimization import oracle
        return getattr(oracle, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
