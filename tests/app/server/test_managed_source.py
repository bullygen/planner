"""The projection preserves public MSB meaning and never executes user Python."""

from collections import Counter
from copy import deepcopy
from runpy import run_path

import pytest
from aps_app.projects.code.managed import BEGIN, END, comments, generate, parse, patch, source_hash

from planner.domain import PipelineDefinition
from planner.errors import PlannerError


def graph(name='plan'):
    return PipelineDefinition(name=name, steps={
        'first': {'operation': 'inspect', 'obj': None, 'get': 'name'},
        'last': {'operation': 'inspect', 'obj': None, 'get': 'name', 'after': ['first']}}).to_dict()


def test_public_constructor_roundtrip_and_stable_source_spans(tmp_path):
    entity = graph()
    source = generate(entity)
    assert source.entity == entity
    assert patch(source.text, entity).text == source.text
    assert set(source.source_map) == {'first', 'last'}
    # Only our generated, closed fixture is executed here, never user text.
    program = tmp_path / 'workflow.py'
    program.write_text(source.text)
    namespace = run_path(str(program))
    assert namespace['workflow'].to_dict() == entity
    for span in source.source_map.values():
        assert span['source_hash'] == source_hash(source.text)
        start, end = span['start'], span['end']
        assert start[0] <= end[0]


def test_adjacent_python_and_comments_survive_minimal_edits_and_deletion(tmp_path):
    side_effect = tmp_path / 'must-not-exist'
    adjacent = f'\nopen({str(side_effect)!r}, "w").write("never")\n'
    source = generate(graph()).text.replace("'first':", "# first handwritten explanation\n          'first':")
    source = '# file header\n' + source + adjacent
    parsed = parse(source)
    assert parsed.opaque_ranges and not side_effect.exists()
    desired = deepcopy(parsed.entity)
    desired['name'] = 'plan_copy'
    desired['steps']['first']['get'] = 'type'
    edited = patch(source, desired)
    assert edited.text.startswith('# file header\n') and edited.text.endswith(adjacent)
    assert Counter(comments(edited.module)) == Counter(comments(parsed.module))
    assert edited.entity == desired and not side_effect.exists()
    desired['steps'].pop('first')
    desired['steps']['last']['after'] = []
    desired['steps']['new-id'] = {'operation': 'inspect', 'obj': None, 'get': 'name'}
    removed = patch(edited.text, desired)
    assert Counter(comments(removed.module)) == Counter(comments(parsed.module))
    assert set(removed.source_map) == {'last', 'new-id'}
    assert removed.text.endswith(adjacent) and not side_effect.exists()


@pytest.mark.parametrize('value', ['dict()', '{**{}}', '{"steps": []}', '{"a": 1, "a": 2}',
    '{"type": "PipelineDefinition", "name": f"x{1}"}', '{"a": [x for x in []]}',
    '{"a": b"bytes"}', '{"a": 1e999}', '{"a": [*[]]}'])
def test_dynamic_or_nonportable_declarations_are_rejected(value):
    text = f'{BEGIN}\nworkflow = PipelineDefinition.from_dict({value})\n{END}\n'
    with pytest.raises(PlannerError, match='1270_SOURCE_GRAMMAR'):
        parse(text)


def test_marker_spoofing_and_syntax_errors_are_not_applied():
    text = generate(graph()).text
    for invalid in (text + BEGIN + '\n', text.replace(BEGIN, '"' + BEGIN + '"'),
                    text.replace('workflow =', 'other ='), text.replace(END, 'oops(\n' + END)):
        with pytest.raises(PlannerError, match='1270_SOURCE_GRAMMAR|1299_SOURCE_SYNTAX'):
            parse(invalid)


def test_source_limits_and_python_string_literal_roundtrip():
    with pytest.raises(PlannerError, match='SOURCE_LIMIT'):
        parse('#' * (512 * 1024 + 1))
    entity = graph('русское имя')
    entity['steps']['first']['get'] = 'quotes \' " \\ and\nline'
    assert generate(entity).entity == entity


def test_reordered_keys_and_bool_to_int_are_not_equal_literal_patches():
    entity = graph()
    entity['steps']['first']['flag'] = True
    source = generate(entity)
    entity['steps'] = dict(reversed(list(entity['steps'].items())))
    entity['steps']['first']['flag'] = 1
    edited = patch(source.text, entity)
    assert list(edited.entity['steps']) == ['last', 'first']
    assert type(edited.entity['steps']['first']['flag']) is int
