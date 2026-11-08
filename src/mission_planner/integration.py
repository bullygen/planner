"""Небольшой Python API подключения вычислений без собственного класса движка."""
from mission_planner.app.extensions import SystemInputAdapter
from mission_planner.app.functional_modules import Module, notebook_plugins, plugin
from mission_planner.plugins.scheduler.optimization.oracle import GdsOracleAdapter, OracleDecision

__all__ = ['GdsOracleAdapter', 'Module', 'OracleDecision', 'SystemInputAdapter', 'notebook_plugins', 'plugin']
