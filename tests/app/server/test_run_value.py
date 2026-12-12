"""Recorded scalar lookup preserves null, escaped paths and external payload boundaries."""

from types import SimpleNamespace

import pytest

from aps_app.projects.results.run_value import recorded_value
from planner.errors import PlannerError


def select(document, path):
    result = SimpleNamespace(name='answer', to_dict=lambda: document)
    return recorded_value(None, {'answer': 'digest'}, result, operation='inspect', step=None, path=path)['value']


def test_pointer_reads_recorded_null_zero_and_escaped_keys():
    doc = {'a/b': {'~': [None, 0, False]}}
    assert select(doc, '/a~1b/~0/0') is None
    assert select(doc, '/a~1b/~0/1') == 0
    assert select(doc, '/a~1b/~0/2') is False
    for suffix in ('3', '-1', '00', '-', 'x'):
        with pytest.raises(PlannerError, match='RUN_FIELD_NOT_FOUND'):
            select(doc, '/a~1b/~0/' + suffix)


def test_payload_reference_is_readable_without_guessing_external_measurements():
    doc = {'type': 'TwinRunResult', 'telemetry': [], 'payload_refs': {'telemetry': {'sha256': 'abc'}}}
    with pytest.raises(PlannerError, match='RUN_FIELD_EXTERNAL'):
        select(doc, '/telemetry/0')
    assert select(doc, '/payload_refs/telemetry/sha256') == 'abc'
    with pytest.raises(PlannerError, match='RUN_FIELD_LIMIT'):
        select({'text': 'я' * 2049}, '/text')
