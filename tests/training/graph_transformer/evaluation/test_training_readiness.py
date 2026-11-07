"""Training §49: порог post-repair feasibility на готовых исходах, без модели."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.evaluation import benchmark
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_gates import (
    validate_gate_evidence,
)
from mission_planner.plugins.training.graph_transformer.inference import engine as inference
from training.graph_transformer.evaluation.benchmark_fixtures import admission_evidence, ranking


@pytest.mark.parametrize('value', [None, True, '0.9', 0., -.1, 1.1, float('nan'), float('inf')])
def test_feasibility_threshold_is_explicit_before_loading_weights(tmp_path, monkeypatch, value):
    def forbidden(*args, **kwargs): pytest.fail('Missing or invalid acceptance threshold reached model loading')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    config = {} if value is None else {'minimum_structural_feasible_fraction': value}
    with pytest.raises(PlannerError, match='BENCHMARK_CONFIG_INVALID'):
        benchmark.benchmark_model(NS(artifact_store=object(), run_directory=tmp_path), NS(contract={}), NS(manifest={}), config)


@pytest.mark.parametrize('threshold,passes', [(2/3, True), (.9, False), (1., False)])
def test_all_test_attempts_including_rejections_are_the_denominator(threshold, passes):
    evidence = admission_evidence()
    rows = evidence['records']
    rejected = deepcopy(rows[0])
    rejected['family_id'] = 'third'
    for method in ('gds', 'learned'):
        rejected[method].update(structural_feasible=False, simulation_success=None, objectives=None)
    rows.append(rejected)
    config = evidence['configuration']
    config['minimum_structural_feasible_fraction'] = threshold
    metrics = benchmark.benchmark_metrics(rows, ranking(), evidence['objective_definitions'], config)
    assert metrics['algorithms']['learned']['structural_feasible_count'] == 2
    assert metrics['algorithms']['learned']['instances'] == 3
    assert metrics['algorithms']['learned']['structural_feasible_fraction'] == 2/3
    assert metrics['gates']['structural_feasibility'] is passes
    metrics['model_diagnostics'] = evidence['metrics']['model_diagnostics']
    metrics['previous_production'] = evidence['metrics']['previous_production']
    metrics['gates'].update(measured_model_diagnostics=True, complete_gds_diagnostics=True)
    metrics['passed'] = all(metrics['gates'].values())
    evidence['metrics'] = metrics
    validate_gate_evidence(evidence)
    if not passes:
        assert not metrics['passed']  # Ни быстрый поиск, ни хороший ranking не отменяют этот gate.
    metrics['gates']['structural_feasibility'] = not passes
    metrics['passed'] = all(metrics['gates'].values())
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)


@pytest.mark.parametrize('field,value', [('instances', 1), ('structural_feasible_count', True),
    ('structural_feasible_count', 3), ('structural_feasible_fraction', True), ('structural_feasible_fraction', .5)])
def test_admission_rejects_inconsistent_feasibility_counts(field, value):
    evidence = admission_evidence()
    evidence['metrics']['algorithms']['learned'][field] = value
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)


def test_old_l2_evidence_does_not_silently_receive_a_new_acceptance_threshold():
    evidence = admission_evidence()
    del evidence['configuration']['minimum_structural_feasible_fraction']
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)
    outer = admission_evidence('l1')
    del outer['configuration']['minimum_structural_feasible_fraction']
    assert validate_gate_evidence(outer) is outer
    assert 'structural_feasibility' not in outer['metrics']['gates']  # L1 проверяет fronts своим контрактом.
