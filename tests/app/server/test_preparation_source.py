"""Preparation fingerprints preserve the declared execution/preparation boundary."""

from copy import deepcopy

import pytest

from aps_app.projects.code.preparation.source import signature
from aps_app.projects.code.project_manifest import check_bundle_sources, manifest
from aps_app.projects.code.project_source import parse
from planner.errors import PlannerError
from .test_source_parameters import source


def test_graph_edits_do_not_require_rebuilding_the_same_world():
    description, files = source()
    changed = deepcopy(files)
    changed['main.py'] = changed['main.py'].replace("get='data'", "get='name'")
    updated = deepcopy(description)
    updated['sections']['program'].update(graph_name='renamed-graph', region='inspect', graph_metadata={'isactive': True})
    assert signature(description, files) == signature(updated, changed)
    assert parse(description, files).entity != parse(updated, changed).entity


@pytest.mark.parametrize('old,new', [
    ('arbitrary_user_builder(name, width, goals)', 'another_builder(name, width, goals)'),
    ('width = 1.5', 'width = 2.0'),
    ('return my_analysis(result)', 'return another_analysis(result)'),
])
def test_code_outside_the_selected_region_remains_a_dependency(old, new):
    description, files = source()
    changed = {'main.py': files['main.py'].replace(old, new)}
    assert signature(description, files) != signature(description, changed)


def test_helper_file_is_pinned_and_its_change_invalidates_preparation():
    description, files = source()
    description['dependencies'] = ['geometry.py']
    files['geometry.py'] = 'def geometry(width):\n    return width * 2\n'
    parsed = parse(description, files)
    assert 'geometry.py' in parsed.files and 'geometry.py' in parsed.document()['files']
    changed = {**files, 'geometry.py': files['geometry.py'].replace('* 2', '* 3')}
    assert signature(description, files) != signature(description, changed)


@pytest.mark.parametrize('dependencies', ['geometry.py', ['../geometry.py'], ['data.json'], ['x.py', 'x.py'], [None]])
def test_dependencies_are_explicit_safe_python_paths(dependencies):
    description, _ = source()
    description['dependencies'] = dependencies
    with pytest.raises(PlannerError, match='0947_PROJECT_SOURCE_INVALID|1656_WORKSPACE_PATH_INVALID'):
        manifest(description)


def test_unsupported_program_does_not_hide_code_from_the_fingerprint():
    description, files = source()
    files['main.py'] = files['main.py'].replace('planner.inspect(world,', 'arbitrary(world,')
    first = signature(description, files)
    assert first['mode'] == 'whole_files'
    changed = {'main.py': files['main.py'].replace("get='data'", "get='name'")}
    assert first != signature(description, changed)


@pytest.mark.parametrize('bundle_files', [['main.py'], ['main.py', 'geometry.py', 'hidden.py']])
def test_preparation_bundle_cannot_omit_or_hide_declared_python_dependencies(bundle_files):
    description, _ = source()
    description['dependencies'] = ['geometry.py']
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_DEPENDENCY'):
        check_bundle_sources(description, {'files': dict.fromkeys(bundle_files)})
