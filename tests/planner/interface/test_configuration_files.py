"""Входные файлы объявляет прибор; HTTP не знает SOAP и не запускает моделей."""

import pytest
from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner.errors import PlannerError
from planner.ports.tasks import ScenarioTask


class InspectImported(ScenarioTask):
    TASK = 'inspect_imported_fixture'
    READ_ONLY = True
    RESULT_TYPES = (dict,)
    INPUT_FORMATS = {'dataproduct': ('laboratory-1.0',)}

    def run_dataproduct(self, obj, attributes):
        return obj.data


@pytest.mark.parametrize('field', ['configuration_files', 'configuration_file_keys'])
@pytest.mark.parametrize('values', [('a', 'a'), ('../a',), ('/a',), ('a\\b',), ('.',), ('',), (None,), ['a']])
def test_invalid_plugin_file_declarations_are_rejected(field, values):
    with pytest.raises(PlannerError, match='PLUGIN_INPUT_FILES_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', **{field: values}),))
