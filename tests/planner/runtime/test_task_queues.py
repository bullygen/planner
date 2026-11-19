"""Очереди неизвестного плагина: только literal объекты и записи, без обучения/физики."""

import pytest

from planner.runtime.extensions import ApplicationPlugin, validate_plugins

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.ports.tasks import ScenarioTask


class LabCopy(ScenarioTask):
    TASK = 'laboratory_copy'
    RESULT_TYPES = (DataProduct,)

    def run_dataproduct(self, obj, attributes):
        result = obj.clone()
        result.data = {'copied': True}
        return self.keep(result)


class LabTrainerCopy(LabCopy):
    TASK = 'laboratory_second_pool'
    EXECUTION_KIND = 'trainer'


class LabView(ScenarioTask):
    TASK = 'laboratory_view'
    READ_ONLY = True
    RESULT_TYPES = (dict,)

    def run_dataproduct(self, obj, attributes):
        return obj.data


@pytest.mark.parametrize('attributes', [{'EXECUTION_KIND': 'gpu'}, {'EXECUTION_KIND': None},
                                     {'READ_ONLY': 'false'}, {'TASK': ''}])
def test_invalid_task_execution_metadata_rejected(attributes):
    task = type('Broken', (LabCopy,), attributes)
    with pytest.raises(PlannerError, match='PLUGIN_TASK_INVALID'):
        validate_plugins((ApplicationPlugin(name='broken', tasks=(task,)),))
