"""Opaque byte fixtures verify cache identity; no delay calculation is replaced."""

import os

import pytest

from mission_planner.errors import PlannerError
from mission_planner.app.provenance import evaluation_input_manifest
from mission_planner.plugins.outer.optimization.nsga import EvaluationCache
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from application.test_provenance import fake_evaluation


def configured(tmp_path):
    for name in ('ephemeris', 'eop', 'VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat'):
        (tmp_path / name).write_bytes(b'identity fixture before')
    intent = demo_intent(scan_count=1)
    intent.scenario.profile.observation = 'eop'
    intent.scenario.config['science'] = {'delay_model': {'engine': 'ariadna',
        'ephemeris_path': str(tmp_path / 'ephemeris'), 'eop_path': str(tmp_path / 'eop')}}
    return intent


def test_same_path_replacement_invalidates_cached_evaluation(tmp_path):
    intent = configured(tmp_path)
    cache = EvaluationCache(tmp_path / 'cache', versions={})
    calls = []
    def evaluate(value):
        calls.append(value.name)
        return fake_evaluation(value)
    first = cache.evaluate(intent, evaluate)[1]
    assert cache.evaluate(intent, evaluate)[1] == first and len(calls) == 1
    path = tmp_path / 'eop'
    stamp = path.stat()
    path.write_bytes(b'identity fixture AFTER!')
    assert path.stat().st_size == stamp.st_size
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert cache.evaluate(intent, evaluate)[1] != first and len(calls) == 2


def test_changed_inputs_cannot_publish_result_or_resume_same_search(tmp_path):
    intent = configured(tmp_path)
    inputs = evaluation_input_manifest(intent)
    cache = EvaluationCache(tmp_path / 'cache', versions={'evaluation_inputs': inputs})
    def evaluate(value):
        (tmp_path / 'ephemeris').write_bytes(b'changed during execution')
        return fake_evaluation(value)
    with pytest.raises(PlannerError, match='EVALUATION_INPUT_CHANGED'):
        cache.evaluate(intent, evaluate)
    assert not list((tmp_path / 'cache').glob('*.json'))
    with pytest.raises(PlannerError, match='EVALUATION_INPUT_CHANGED'):
        cache.evaluate(intent, lambda value: pytest.fail('Changed input reached evaluator'))


def test_science_disabled_does_not_open_configured_external_paths(tmp_path):
    intent = configured(tmp_path)
    intent.scenario.profile.observation = ''
    (tmp_path / 'ephemeris').unlink()
    assert all(not value for value in evaluation_input_manifest(intent).values())
