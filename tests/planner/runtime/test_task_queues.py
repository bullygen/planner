"""Очереди неизвестного плагина: только literal объекты и записи, без обучения/физики."""

import pytest

from planner.errors import PlannerError
from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner.ports.tasks import project_task


@pytest.mark.parametrize('attributes', [{'execution_kind': 'gpu'}, {'execution_kind': None},
                                     {'read_only': 'false'}, {'name': ''}])
def test_invalid_task_execution_metadata_rejected(attributes):
    task = project_task(inputs=(dict,), results=(dict,), **({'name': 'sample'} | attributes))(dict)
    with pytest.raises(PlannerError, match='PLUGIN_TASK_INVALID'):
        validate_plugins((ApplicationPlugin(name='broken', tasks=(task,)),))
