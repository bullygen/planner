"""Представление общего состава через существующий MSB run_task."""
from typing import ClassVar

from mission_planner.domain import PipelineDefinition
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, read_system, system_view
from mission_planner.ports.tasks import ScenarioTask


class InspectExperimentSystem(ScenarioTask):
    """Прочитать состав, размещение приборов и общие носители без запуска моделей."""

    TASK = 'inspect_experiment_system'
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (SYSTEM_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('EXPERIMENT_SYSTEM_INVALID', 'Просмотр использует сохранённый состав без новых параметров')
        value = read_system(self.planner.materialize(obj))
        report = system_view(value)
        items = {item.name: item for item in self.planner.project.get_items()}
        references = []
        for section in ('components', 'connections'):
            for item in value[section]:
                name = item.get('input_ref')
                if name is not None:
                    references.append({'section': section, 'id': item['id'], 'name': name,
                                       'present': name in items,
                                       'type': type(items[name]).__name__ if name in items else None})
        name = value.get('workflow_ref')
        if name is not None:
            references.append({'section': 'workflow', 'name': name,
                'present': isinstance(items.get(name), PipelineDefinition),
                'type': type(items[name]).__name__ if name in items else None})
        report['project_references'] = references
        report['model_inputs_checked'] = False
        return report


TASKS = (InspectExperimentSystem,)
