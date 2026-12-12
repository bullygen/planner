"""Небольшой Python API подключения вычислений без собственного класса движка."""
from typing import TYPE_CHECKING

from planner.ports import ApplicationPlugin, SystemInputAdapter
from planner.runtime.functional_modules import Module, notebook_plugins, plugin
from planner.operations.workflow import PlannerOperation
from planner.ports.operation import OperationDescriptor, object_schema
from planner.ports.tasks import ScenarioTask
from planner.ports.execution_context import EngineContext, EngineFactory

if TYPE_CHECKING:
    from planner.plugins.scheduler.optimization.oracle import GdsOracleAdapter, OracleDecision

__all__ = ['ApplicationPlugin', 'EngineContext', 'EngineFactory', 'GdsOracleAdapter', 'Module', 'OperationDescriptor', 'OracleDecision',
           'PlannerOperation', 'ScenarioTask', 'SystemInputAdapter', 'notebook_plugins', 'object_schema', 'plugin']


def __getattr__(name):
    if name in {'GdsOracleAdapter', 'OracleDecision'}:
        from planner.runtime.dependencies import require_module
        require_module('gds', extra='models')
        from planner.plugins.scheduler.optimization import oracle
        return getattr(oracle, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
