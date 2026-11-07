"""Малые заданные вероятности/ранги и streaming holdouts; без Torch и L3/L4."""

import json
import sqlite3
import sys
from types import SimpleNamespace as NS

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import publish_json, publish_records, read_json
from mission_planner.plugins.training.graph_transformer.evaluation import model_diagnostics as diagnostics
from mission_planner.storage.local_project_store import ProjectStore, digest


def test_brier_and_reliability_bins_preserve_zero_one_and_empty_bins():
    value = diagnostics.Calibration([0., .2, .4, .6, 1.])
    for probability, observed in zip([.1, .9, .8, .3], [False, True, True, False]):
        value.add(probability, observed)
    result = value.result()
    assert result['brier'] == pytest.approx(.0375)
    assert result['bins'][2]['fraction_positive'] is None
    endpoints = diagnostics.Calibration([0., .5, 1.])
    endpoints.add(0., False)
    endpoints.add(1., True)
    assert [row['count'] for row in endpoints.result()['bins']] == [1, 1]
    with pytest.raises(PlannerError, match='BENCHMARK_PREDICTION_INVALID'):
        value.add(1.01, True)


def test_spearman_ties_reverse_order_and_missing_variation():
    assert diagnostics.rank_summary([1., 2., 2., 4.], [4., 3., 3., 1.])['spearman_rho'] == pytest.approx(-1.)
    assert diagnostics.rank_summary([1., 1.], [2., 3.])['unavailable_reason'] == 'constant_series'
    assert diagnostics.rank_summary([], [])['spearman_rho'] is None
    with pytest.raises(PlannerError, match='BENCHMARK_PREDICTION_INVALID'):
        diagnostics.rank_summary([float('nan')], [1.])


@pytest.mark.parametrize('options', [
    {'calibration_bins': [0., .7, .3, 1.]}, {'calibration_bins': [0., 2.]},
    {'max_episodes_per_split': {'test': True, 'ood_test': 2}},
])
def test_diagnostic_configuration_rejects_ambiguous_bins_or_budgets(options):
    with pytest.raises(PlannerError, match='BENCHMARK_DIAGNOSTICS_INVALID'):
        diagnostics.diagnostic_configuration({'max_ranking_pairs': 2, 'diagnostics': options})


def test_streaming_diagnostics_only_use_holdouts_and_resume_without_prediction(monkeypatch, tmp_path):
    from mission_planner.domain import DatasetManifest
    store = ProjectStore(tmp_path / 'data')
    project = store.create('diagnostics')
    planner = NS(project=project, artifact_store=store, run_directory=tmp_path / 'run', control=None, progress=None,
                 registry=NS(application_plugins=lambda: ()))
    rows = []
    for index, (family, split, observed) in enumerate([
        ('train', 'train', True), ('a', 'test', False), ('a', 'test', True),
        ('b', 'test', False), ('b', 'test', True), ('ood', 'ood_test', True)]):
        record = publish_json(planner, 'fixture-plan', {'index': index, 'ood': split == 'ood_test'})
        episode = {'episode_id': str(index), 'family_id': family, 'split': split, 'plan_ref': record.to_dict(),
                   'structural_feasible': observed, 'simulation_success': observed, 'metrics': {'objective:score': float(index)}}
        reference = publish_json(planner, 'fixture-episode', episode)
        rows.append({'episode_id': str(index), 'split': split, 'reference': reference.to_dict()})
    reference, _ = publish_records(planner, 'episodes-index', rows)
    dataset = DatasetManifest(name='fixture', manifest={'dataset_id': 'fixture'}, artifacts=[reference])
    bundle = NS(contract={'weights_sha256': 'fixture', 'regression_heads': ['objective:score']},
                ood=lambda graph, **kwargs: {'detected': graph['ood']})
    def restore(planner, record):
        return {'graph': {'goal_ids': ['a', 'b'], 'node_features': [[0.], [0.]], **record}}, NS(), NS()
    monkeypatch.setattr(diagnostics, 'restore_plan', restore)
    calls = []
    def predict(bundle, intent, plan, graph, *, role, plugins):
        assert role == 'l1_values'
        calls.append(graph['index'])
        probability = .9 if graph['index'] % 2 == 0 else .1
        return {'p_structural_feasible': probability, 'p_simulation_success': probability,
                'metrics': {'objective:score': float(graph['index'])}}
    monkeypatch.setitem(sys.modules, 'mission_planner.plugins.training.graph_transformer.inference.engine', NS(value_prediction=predict))
    config = {'role': 'l1', 'max_ranking_pairs': 10, 'minimum_test_families': 2, 'confidence': .95, 'learned_outer': {}}
    result = diagnostics.evaluate_model_diagnostics(planner, bundle, dataset, config, directory=tmp_path / 'check')
    assert calls == [1, 2, 3, 4]
    assert result['episodes'] == 5 and result['measured_test_family_coverage']
    assert result['splits']['test']['calibration']['p_simulation_success']['brier'] == pytest.approx(.01)
    assert result['splits']['test']['ranking_family_mean']['objective:score']['mean'] == pytest.approx(1.)
    assert result['splits']['ood_test']['counts']['ood_detected'] == 1
    assert result['splits']['ood_test']['calibration']['p_simulation_success']['brier'] is None
    repeated = diagnostics.evaluate_model_diagnostics(planner, bundle, dataset, config, directory=tmp_path / 'check')
    assert repeated == result and calls == [1, 2, 3, 4]
    # Вычисленные данные опубликованы с проверяемыми hash и читаются отдельным потоком.
    from mission_planner.plugins.training.core.storage import iter_records
    assert len(list(iter_records(planner, result['predictions_ref']))) == 5
    db = sqlite3.connect(next((tmp_path / 'check').glob('*.sqlite')))
    db.execute("UPDATE samples SET sha256='changed' WHERE episode='1'")
    db.commit()
    db.close()
    with pytest.raises(PlannerError, match='CACHE_CORRUPTED'):
        diagnostics.evaluate_model_diagnostics(planner, bundle, dataset, config, directory=tmp_path / 'check')
