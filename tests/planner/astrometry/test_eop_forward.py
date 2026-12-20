"""Full external ARIADNA observations and finite differences; no local delay model."""
import numpy as np
import pytest
from tests.fixtures.ariadna_cases import execution

from planner.errors import PlannerError
from planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from planner.plugins.science.astrometry.ariadna_eop import AriadnaEopProgram


@pytest.fixture(scope='module')
def observed():
    run = execution()
    run.schedule.scenario.config['science']['true_parameter_offsets'][:3] = [1e-8,-2e-8,1e-4]
    return run, EopObservationEngine().generate(run, seed=42)


def test_full_native_mean_and_derivatives_are_used_for_each_baseline(observed):
    run, data = observed
    assert data.fidelity == 'synthetic_ariadna_vlbi'
    calls = data.provenance['delay_model_calls']
    assert len(calls) == 8
    assert all(c['model'] == 'Interferometer_Delay_Model' and c['settings']['tropo'] for c in calls)
    assert all(c['upstream_commit'] == '1eb9cb7688c433254627fb32331122c5ac2b3c6a' for c in calls)
    assert data.arrays['forward_model'] == 'ariadna' and len(data.records) == 3
    program = AriadnaEopProgram(run.schedule.scenario, run.executed_actions)
    true = program.calculate(run.schedule.scenario.config['science']['true_parameter_offsets'][:3])
    for record in data.records:
        expected = program.delay(true, record['source_id'], record['station_a'], record['station_b'], record['time_s'])
        assert record['expected_delay_s'] == expected
        assert record['partials']['ut1_s'] != 0
        reverse = program.delay(true, record['source_id'], record['station_b'], record['station_a'], record['time_s'])
        assert reverse == -expected
    assert np.isfinite(data.arrays['design']).all()
    from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    inference = FisherScienceEngine().infer(data)
    assert any('ARIADNA' in text for text in inference.applicability)
    assert not any('без полной релятивистской' in text for text in inference.applicability)


def test_generating_data_does_not_modify_catalogues_or_execution(observed):
    run, data = observed
    original = run.schedule.to_dict()
    again = EopObservationEngine().generate(run, seed=42)
    assert again.records == data.records
    assert again.provenance == data.provenance
    assert run.schedule.to_dict() == original


def test_arbitrary_clock_truth_is_not_replaced_with_a_local_model():
    run = execution()
    run.schedule.scenario.config['science']['true_parameter_offsets'][3] = 1e-9
    with pytest.raises(PlannerError, match='DELAY_MODEL_PARAMETER_UNSUPPORTED'):
        EopObservationEngine().generate(run)


def test_no_delay_configuration_means_no_scientific_generator():
    from types import SimpleNamespace
    from tests.fixtures.antenna import demo_intent
    intent = demo_intent(scan_count=1)
    with pytest.raises(PlannerError, match='DELAY_MODEL_REQUIRED'):
        EopObservationEngine().generate(SimpleNamespace(schedule=SimpleNamespace(scenario=intent.scenario)))


def test_ground_receipt_must_match_pinned_inputs(tmp_path, monkeypatch):
    """Проверка квитанции до публикации. Численные результаты здесь не используются."""
    from types import SimpleNamespace
    from planner.plugins.science.astrometry import ariadna
    from planner.plugins.science.astrometry.ariadna import file_identity
    from planner.plugins.science.astrometry.ariadna_inputs import pin_files
    from planner.storage.local_project_store import ProjectStore

    run = execution()
    scene = run.schedule.scenario
    model = scene.config['science']['delay_model']
    store = ProjectStore(tmp_path / 'projects')
    store.create('test')
    small = tmp_path / 'opaque-jpl'
    small.write_bytes(b'identity fixture')
    del model['ephemeris_path']
    model['file_refs'] = pin_files(store, 'test', ephemeris=small, eop=model.pop('eop_path'))
    program = AriadnaEopProgram(scene, run.executed_actions, artifact_store=store, project_id='test')

    def wrong_receipt(*, cfx_path, eop_path, **options):
        inputs = {key: file_identity(path) for key, path in program.paths.items()}
        inputs.update(cfx=file_identity(cfx_path), eop=file_identity(eop_path))
        inputs['ephemeris']['sha256'] = '0' * 64
        return SimpleNamespace(provenance={'inputs': inputs})

    monkeypatch.setattr(ariadna, 'compute_polynomials', wrong_receipt)
    with pytest.raises(PlannerError, match='DELAY_MODEL_INPUT_CHANGED'):
        program.calculate()
    assert not program.provenance
