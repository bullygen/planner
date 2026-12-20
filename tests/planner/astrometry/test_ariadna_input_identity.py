"""Opaque byte fixtures verify cache identity; no delay calculation is replaced."""

import os

import pytest

from planner.errors import PlannerError
from planner.runtime.provenance import evaluation_input_manifest
from planner.plugins.outer.optimization.nsga import EvaluationCache
from tests.fixtures.antenna import demo_intent
from tests.planner.runtime.test_provenance import fake_evaluation


def test_pinned_delay_files_are_project_scoped_and_use_the_same_content_identity(tmp_path):
    from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES, input_paths, pin_files
    from planner.plugins.runtime_provenance import evaluation_inputs
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path / 'projects')
    store.create('a')
    store.create('b')
    for name in ('binary', 'c04', *CATALOGUES):
        (tmp_path / name).write_bytes(name.encode() + b' input bytes')
    refs = pin_files(store, 'a', ephemeris=tmp_path / 'binary', eop=tmp_path / 'c04')
    intent = demo_intent(scan_count=1)
    intent.snapshot.profile.observation = 'eop'
    config = {'engine': 'ariadna', 'file_refs': refs}
    intent.snapshot.config['science'] = {'delay_model': config}
    assert evaluation_inputs(intent)['delay_model']['ephemeris']['sha256'] == refs['ephemeris']['sha256']
    assert input_paths(config, store=store, project_id='a')['eop'].read_bytes() == b'c04 input bytes'
    with pytest.raises(PlannerError, match='0085_ARTIFACT_CORRUPTED') as missing:
        input_paths(config, store=store, project_id='b')
    assert missing.value.details['sha256'] in {ref['sha256'] for ref in refs.values()}
    with pytest.raises(PlannerError, match='DELAY_MODEL_CONFIG_INVALID'):
        input_paths(config | {'ephemeris_path': str(tmp_path / 'binary')}, store=store, project_id='a')
    for change in ({'relative_path': 'files/private'}, {'sha256': 'x' * 64}, {'size_bytes': 0}):
        with pytest.raises(PlannerError, match='DELAY_MODEL_INPUT_INVALID'):
            input_paths({'file_refs': refs | {'eop': refs['eop'] | change}}, store=store, project_id='a')


def configured(tmp_path):
    for name in ('ephemeris', 'eop', 'VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat'):
        (tmp_path / name).write_bytes(b'identity fixture before')
    intent = demo_intent(scan_count=1)
    intent.snapshot.profile.observation = 'eop'
    intent.snapshot.config['science'] = {'delay_model': {'engine': 'ariadna',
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
    intent.snapshot.profile.observation = ''
    (tmp_path / 'ephemeris').unlink()
    assert all(not value for value in evaluation_input_manifest(intent).values())
