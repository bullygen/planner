"""Сохранённые векторы ошибок и три учебные задержки; без GDS/MC/реальных ПВЗ."""

from types import SimpleNamespace

import numpy as np
import pytest

from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.antenna.antenna_scope import observation_model_scope
from mission_planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors
from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from mission_planner.plugins.twin.antenna.antenna_recovery_metrics import science_summary
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def error_row(weight, error, *, identifiable=True):
    """Заданные ошибки в физических единицах, не результат симуляции сети."""
    scales = np.array([1e-9, 1e-9, 1e-5])
    return {'weight': weight, 'science': {'metrics': {'identifiable': identifiable},
        'inference': {'parameter_names': ['xp_rad', 'yp_rad', 'ut1_s'],
                      'truth': [0., 0., 0.], 'estimate': (np.asarray(error)*scales).tolist(),
                      'covariance': np.diag(scales**2).tolist()}}}


def test_weighted_population_spread_bias_rmse_and_conditional_mass():
    rows = [error_row(.2, [1, 2, 3]), error_row(.6, [3, 2, 1]),
            error_row(.2, [100, 100, 100], identifiable=False)]
    report = summarize_eop_errors(rows, .95)
    scales = np.array([1e-9, 1e-9, 1e-5])
    np.testing.assert_allclose(np.asarray(report['bias'])/scales, [2.5, 2., 1.5])
    np.testing.assert_allclose(np.asarray(report['std'])/scales, [np.sqrt(.75), 0., np.sqrt(.75)], atol=1e-14)
    np.testing.assert_allclose(np.asarray(report['rmse'])/scales, [np.sqrt(7), 2., np.sqrt(3)])
    np.testing.assert_allclose(np.asarray(report['rmse'])**2, np.asarray(report['std'])**2+np.asarray(report['bias'])**2)
    assert report['coverage'] == pytest.approx([.25, 0., .75])
    assert report['identifiable_probability_mass'] == pytest.approx(.8)
    assert report['sample_count'] == 2 and report['std_definition'] == 'weighted_empirical_population'


def test_missing_mass_and_incompatible_parameter_basis_are_not_mixed():
    assert summarize_eop_errors([], .95) == {}
    assert summarize_eop_errors([error_row(0., [1, 2, 3])], .95) == {}
    rows = [error_row(.5, [1, 2, 3]), error_row(.5, [1, 2, 3])]
    rows[1]['science']['inference']['parameter_names'].reverse()
    with pytest.raises(PlannerError, match='EOP_ENSEMBLE_BASIS_MISMATCH'):
        summarize_eop_errors(rows, .95)
    rows[1] = error_row(.5, [float('nan'), 2, 3])
    with pytest.raises(PlannerError, match='EOP_ENSEMBLE_INVALID'):
        summarize_eop_errors(rows, .95)


def test_common_assessment_exports_eop_statistics_without_stochastic_science_run(monkeypatch):
    """Один контрактный случай с заданным линейным observation engine 3×3."""
    from antenna.test_antenna_recovery import fixture
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    plan, registry = fixture(monkeypatch)
    registry.engines['observation'].exposure_actions = lambda schedule: [a.name for a in schedule.actions if a.kind == 'science_scan']
    report = assess_ensemble(plan, registry, {'seed': 53, 'samples_per_stratum': 1})
    assert report['inference']['std'] == [0., 0., 0.]
    assert report['inference']['bias'] == [0., 0., 0.]
    assert report['inference']['identifiable_probability_mass'] == 1.
    assert report['samples'][0]['science']['inference']['information_accumulation']['curve']==[]
    assert 'observation_progress' not in report['samples'][0]['science']['inference']


def test_model_scope_preserved_in_small_generator_gls_recovery_and_failed_inference():
    from astrometry.ariadna_cases import scientific_intent
    intent = scientific_intent()
    goal = intent.goals.get_items()[0]
    action = Action(name='scan', goal_id=goal.name, target_id=goal.target_id, kind='science_scan',
                    resources=goal.resources, start_s=60., duration_s=25.)
    plan = ScheduleCandidate(name='fixture', scenario=intent.scenario, goals=intent.goals, actions=[action])
    # Вход успешного L3 задан тестом; движение/планирование здесь не запускаются.
    execution = SimpleNamespace(name='fixture', schedule=plan, executed_actions=[action], telemetry=[])
    data = EopObservationEngine().generate(execution, seed=53)
    assert len(data.records) == 3
    scope = data.provenance['model_scope']
    assert scope == observation_model_scope()
    assert 'wet_atmosphere_delay' in scope['modeled_random_errors']
    assert not scope['optional_systematics'] and 'rfi_dependent_bias' in scope['not_modeled_yet']
    science = FisherScienceEngine().infer(data)
    assert science.metrics['identifiable']
    assert science.provenance['model_scope'] == scope
    assert science_summary(execution, data, science, [])['model_scope'] == scope
    science.provenance['model_scope']['not_modeled_yet'].clear()
    assert scope['not_modeled_yet']
    singular = data.clone()
    singular.scenario.config['science'].pop('prior_covariance_scaled')
    unidentifiable = FisherScienceEngine().infer(singular)
    assert not unidentifiable.metrics['identifiable']
    assert unidentifiable.provenance['model_scope'] == scope
    empty = data.clone(); empty.records = []
    assert FisherScienceEngine().infer(empty).provenance['model_scope'] == scope
    custom = data.clone(); custom.provenance.pop('model_scope')
    assert FisherScienceEngine().infer(custom).provenance['model_scope'] is None
