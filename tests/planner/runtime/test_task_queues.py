"""Очереди неизвестного плагина: только literal объекты и записи, без обучения/физики."""

import pytest

from planner.errors import PlannerError
from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from tests.fixtures.laboratory import LabCopy


@pytest.mark.parametrize('attributes', [{'EXECUTION_KIND': 'gpu'}, {'EXECUTION_KIND': None},
                                     {'READ_ONLY': 'false'}, {'TASK': ''}])
def test_invalid_task_execution_metadata_rejected(attributes):
    task = type('Broken', (LabCopy,), attributes)
    with pytest.raises(PlannerError, match='PLUGIN_TASK_INVALID'):
        validate_plugins((ApplicationPlugin(name='broken', tasks=(task,)),))
