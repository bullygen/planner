"""Composition of installed planning and training routes; no model execution."""

from mission_planner.app.extensions import ScenarioWorkflow
from mission_planner.domain import ExperimentIntent
from mission_planner.errors import PlannerError


def prepare_planning(name, source, operation, attributes, configuration):
    if source.scenario.scenario != name:
        raise PlannerError('SCENARIO_INPUT', 'Сценарий намерения не совпадает с выбранным маршрутом')
    if configuration is not None:
        raise PlannerError('SCENARIO_CONFIGURATION_UNUSED', 'Параметры операции задаются через attributes')
    return [(operation or 'evaluate', attributes)]


def workflows():
    from mission_planner.scenarios.spacecraft.workflows import configure_parser, prepare_environment
    from mission_planner.scenarios.training import workflow as training_workflow
    planning = ScenarioWorkflow(input_type=ExperimentIntent, prepare=prepare_planning)
    spacecraft = ScenarioWorkflow(input_type=ExperimentIntent, prepare=prepare_planning,
                                   configure_parser=configure_parser, prepare_environment=prepare_environment)
    return {'antennaarray': planning, 'spacecraft': spacecraft, 'svlbi': spacecraft, 'training': training_workflow()}
