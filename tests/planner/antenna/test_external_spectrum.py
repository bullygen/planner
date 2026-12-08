"""Настоящие SciPy-генерация/обработка и антенный L3; неизвестные результаты сохраняются."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from planner.errors import PlannerError


@pytest.fixture(scope='module')
def module():
    try:
        import scipy_spectrum_example
        return scipy_spectrum_example
    except ImportError:
        path = Path(__file__).resolve().parents[3] / 'tutorials/antenna/16_external_spectrum.py'
        spec = importlib.util.spec_from_file_location('external_spectrum_example', path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module


@pytest.fixture(scope='module')
def execution(module):
    planner, intent = module.example_planner(science=True)
    schedule = planner.schedule(intent)
    result = planner.simulate(schedule)
    assert result.success
    return result


def test_external_l4_runs_full_public_pipeline_and_scipy(module, monkeypatch):
    original = module.least_squares
    calls = []
    def observed(*args, **kwargs):
        calls.append(kwargs['loss'])
        return original(*args, **kwargs)
    monkeypatch.setattr(module, 'least_squares', observed)
    planner, intent = module.example_planner(science=True)
    result = planner.evaluate(intent)
    assert result.feasible and result.science.inference['identifiable']
    assert calls == ['linear']
    assert result.science.metrics['observations'] == 3
    assert result.objectives['spectral_index_uncertainty'] > 0
    assert abs(result.science.metrics['spectral_index'] + .7) < 5 * result.science.metrics['index_sigma']
    assert result.science.provenance['l4_call']['method'] == 'infer'


def test_science_is_opt_in_and_default_does_not_call_external_generator(module, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Наука не включена')
    planner, intent = module.example_planner()
    monkeypatch.setattr(planner.registry.get('observation', 'example-spectrum-observation'), 'generate', forbidden)
    result = planner.evaluate(intent)
    assert result.feasible and result.science is None


def test_seed_and_execution_selection_are_reproducible(module, execution):
    generator = module.SpectrumObservation()
    before = execution.to_dict()
    full = generator.generate(execution, seed=7)
    assert generator.generate(execution, seed=7).to_dict() == full.to_dict()
    assert generator.generate(execution, seed=8).records != full.records
    partial = execution.clone()
    partial.success = False
    partial.executed_actions = partial.executed_actions[:1]
    data = generator.generate(partial, seed=7)
    assert len(data.records) == 1 and data.records[0] == full.records[0]
    assert len(data.arrays['excluded']) == 2
    assert execution.to_dict() == before


@pytest.mark.parametrize('missing', ['execution', 'source', 'receiver'])
def test_no_measurement_stays_unknown(module, execution, missing):
    source = execution.clone()
    if missing == 'execution':
        source.success = False
        source.executed_actions = []
    else:
        source.schedule.scenario.config['external_spectrum']['true_flux_jy' if missing == 'source' else 'sefd_jy'] = None
    data = module.SpectrumObservation().generate(source)
    result = module.SpectrumScience().infer(data)
    assert data.records == [] and result.inference['status'] == 'NO_DATA'
    assert result.metrics['reference_flux_jy'] is result.metrics['spectral_index'] is result.metrics['index_sigma'] is None


def test_one_frequency_does_not_identify_two_parameters(module):
    result = module.fit_spectrum([{'frequency_hz': 1e9, 'flux_jy': value, 'sigma_jy': .1} for value in (1., 1.1, .9)], 1e9)
    assert result['status'] == 'RANK_DEFICIENT' and result['rank'] == 1
    assert result['estimate'] is result['covariance'] is None


def test_known_noiseless_power_law_recovered_without_truth_input(module):
    rows = [{'frequency_hz': frequency, 'flux_jy': 2 * (frequency / 2e9)**(-.7), 'sigma_jy': .05}
            for frequency in (1e9, 2e9, 4e9)]
    result = module.fit_spectrum(rows, 2e9)
    assert result['identifiable'] and result['rank'] == 2 and result['dof'] == 1
    assert result['estimate'] == pytest.approx([2., -.7], abs=1e-8)
    assert result['chi_square'] < 1e-14
    assert np.linalg.eigvalsh(result['covariance']).min() > 0


def test_exhausted_search_is_not_a_zero_error_estimate(module):
    rows = [{'frequency_hz': frequency, 'flux_jy': flux, 'sigma_jy': .05}
            for frequency, flux in ((1e9, 10.), (2e9, 1.), (4e9, .1))]
    result = module.fit_spectrum(rows, 2e9, max_nfev=1)
    assert result['status'] == 'NOT_CONVERGED'
    assert result['estimate'] is result['covariance'] is result['chi_square'] is result['rank'] is None


def test_changed_measurement_is_rejected(module, execution):
    data = module.SpectrumObservation().generate(execution)
    data.records[0]['flux_jy'] += .5
    with pytest.raises(PlannerError, match='SCIENCE_DATA_CHANGED'):
        module.SpectrumScience().infer(data)


def test_changed_true_spectrum_does_not_leak_into_inference(module, execution):
    data = module.SpectrumObservation().generate(execution)
    original = module.SpectrumScience().infer(data)
    data.scenario.config['external_spectrum']['true_flux_jy'] = None
    data.scenario.config['external_spectrum']['true_index'] = 100.
    assert module.SpectrumScience().infer(data).metrics == original.metrics


def test_cancellation_precedes_scipy(module, monkeypatch):
    def cancelled():
        raise PlannerError('0196_CANCELLED', 'Остановка')
    def forbidden(*args, **kwargs):
        pytest.fail('SciPy не должен вызываться после остановки')
    monkeypatch.setattr(module, 'least_squares', forbidden)
    with pytest.raises(PlannerError, match='CANCELLED'):
        module.fit_spectrum([], 1e9, control=cancelled)
    generator = module.SpectrumObservation()
    generator.bind_run_control(SimpleNamespace(check=cancelled))
    with pytest.raises(PlannerError, match='CANCELLED'):
        generator.generate(None)


def test_cancellation_inside_scipy_retains_original_error(module):
    calls = []
    def control():
        calls.append(True)
        if len(calls) == 3:
            raise PlannerError('0196_CANCELLED', 'Остановка внутри вычисления невязок')
    rows = [{'frequency_hz': frequency, 'flux_jy': flux, 'sigma_jy': .05}
            for frequency, flux in ((1e9, 3.), (2e9, 2.), (4e9, 1.))]
    with pytest.raises(PlannerError, match='CANCELLED'):
        module.fit_spectrum(rows, 2e9, control=control)
    assert len(calls) == 3
