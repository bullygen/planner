"""Входные файлы объявляет прибор; HTTP не знает SOAP и не запускает моделей."""

import pytest
from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner.errors import PlannerError


@pytest.mark.parametrize('values', [('a', 'a'), ('../a',), ('/a',), ('a\\b',), ('.',), ('',), (None,), ['a']])
def test_invalid_plugin_file_declarations_are_rejected(values):
    with pytest.raises(PlannerError, match='PLUGIN_INPUT_FILES_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', configuration_files=values),))


def test_plugin_file_keys_also_require_unique_names():
    with pytest.raises(PlannerError, match='PLUGIN_INPUT_FILES_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', configuration_file_keys=('a', 'a')),))
