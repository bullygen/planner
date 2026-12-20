"""Проверочные модули для планирования и регистрации дополнительной операции MSB."""

from planner import MissionPlanner
from planner.domain import Action, DataProduct, MissionProject
from planner.integration import OperationDescriptor, PlannerOperation, notebook_plugins, object_schema
from tests.fixtures.antenna import demo_intent


def action(intent, start):
    goal = intent.goals.get_items()[0]
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
        start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)


def solve(intent, context):
    """Разместить один скан в явно заданное время."""
    return [action(intent, context.parameters['start_s'])]


PARAMETERS = {'type': 'object', 'properties': {'start_s': {'type': 'number', 'default': 60., 'minimum': 0}},
              'additionalProperties': False}


def planner_for(modules, *, directory=None, **plugin_options):
    intent = demo_intent(scan_count=1)
    for module in modules:
        key = {'L1': 'outer', 'L2': 'scheduler', 'L3': 'twin',
               'L4.generate': 'observation', 'L4.infer': 'science'}[module.level]
        setattr(intent.snapshot.profile, key, module.name)
    project = MissionProject(name='functional-modules')
    project.add_item(intent)
    return MissionPlanner(project, plugins=notebook_plugins(*modules, **plugin_options), run_directory=directory), intent


class Double(PlannerOperation):
    OPERATION = 'laboratory__double'

    def _laboratory__double_dataproduct(self, obj, attributes):
        return self.keep(DataProduct(name='doubled', format_id='laboratory-result-1.0',
                                     data={'value': obj.data['value'] * attributes['factor']}))


CONTRACT = OperationDescriptor(id=Double.OPERATION, provider_id='laboratory', provider_version='0.1.0',
    role='analysis', input_types=(DataProduct,), result_types=(DataProduct,),
    input_formats=('laboratory-input-1.0',), result_formats=('laboratory-result-1.0',),
    parameters_schema=object_schema({'factor': {'type': 'integer', 'default': 2}}), permissions=('write',))
