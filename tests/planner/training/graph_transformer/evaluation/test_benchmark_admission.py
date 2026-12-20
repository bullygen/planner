"""Training §50: gates и immutable evidence на заданных записях, без расчёта миссии."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import BenchmarkRun, ModelRegistryEntry
from planner.errors import PlannerError
from planner.plugins.training.core.storage import publish_json
from planner.plugins.training.graph_transformer.evaluation import approval
from planner.plugins.training.graph_transformer.evaluation.benchmark import benchmark_metrics
from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import publish_summary
from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import minimum_feasibility
from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import validate_gate_evidence
from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import outer_metrics
from planner.plugins.training.graph_transformer.evaluation.production_comparison import (
    regression_metrics,
)
from planner.storage.local_project_store import ProjectStore
from tests.fixtures.benchmark import admission_evidence, ranking, save_benchmark


COMMON_GATES = ('enough_test_families', 'no_observed_hidden_physical_failure', 'failure_noninferiority',
                'cost_improvement', 'uses_learned_planning', 'ranking_useful', 'ood_fallback',
                'measured_model_diagnostics', 'complete_gds_diagnostics', 'objective:cost', 'objective:science')
L1_GATES = (*COMMON_GATES, 'complete_pair_timing', 'all_classical_fronts_covered',
            'all_retained_plans_physically_checked', 'objective:benchmark:hypervolume')


@pytest.fixture(scope='module')
def evidence_by_role():
    return {role: admission_evidence(role) for role in ('l1', 'l2')}


@pytest.mark.parametrize('role', ['l1', 'l2'])
@pytest.mark.parametrize('passed', [True, False])
def test_complete_producer_evidence_preserves_success_or_failure(role, passed):
    evidence = admission_evidence(role, passed=passed)
    expected = L1_GATES if role == 'l1' else (*COMMON_GATES, 'structural_feasibility')
    assert set(evidence['metrics']['gates']) == set(expected)
    assert validate_gate_evidence(evidence) is evidence
    assert evidence['metrics']['passed'] is passed


# Both roles check the same common criteria. Each role also has specific criteria.
@pytest.mark.parametrize('role,gate', [
    *(('l1', gate) for gate in L1_GATES),
    ('l2', 'cost_improvement'),
    ('l2', 'structural_feasibility'),
])
def test_every_required_criterion_must_be_present(evidence_by_role, role, gate):
    evidence = deepcopy(evidence_by_role[role])
    del evidence['metrics']['gates'][gate]
    with pytest.raises(PlannerError, match='^0122_BENCHMARK_EVIDENCE_MISMATCH:'):
        validate_gate_evidence(evidence)


@pytest.mark.parametrize('mutate', [
    lambda e: e['metrics'].update(gates={}),
    lambda e: e['metrics']['gates'].update(unknown=True),
    lambda e: e['metrics']['gates'].update(ood_fallback=1),
    lambda e: e['metrics'].update(passed=1),
    lambda e: e['metrics'].update(passed=False),
    lambda e: e['metrics']['intervals']['relative_cost_reduction'].update(interval=[0., 0.]),
    lambda e: e['metrics']['intervals']['science'].update(interval=[-1., -1.]),
    lambda e: e['metrics']['intervals']['ranking_accuracy'].update(interval=[.5, .5]),
    lambda e: e['metrics']['intervals']['new_failure_probability'].update(families=1),
    lambda e: e['metrics']['intervals']['new_failure_probability'].update(interval=[0., 2.]),
    lambda e: e['metrics']['intervals']['cost'].update(interval=[1., -1.]),
    lambda e: e['metrics']['intervals']['cost'].update(interval=None),
    lambda e: e['metrics']['intervals']['cost'].update(families=3),
    lambda e: e['metrics'].update(test_instances=1),
    lambda e: e['metrics'].update(ood_instances=0),
    lambda e: e['metrics'].update(ranking_pairs=0),
    lambda e: e['metrics']['model_diagnostics'].update(measured_test_family_coverage=False),
    lambda e: e['configuration'].update(minimum_test_families=True),
    lambda e: e['configuration'].update(minimum_cost_reduction=float('nan')),
    lambda e: e['configuration'].update(minimum_cost_reduction=1.),
    lambda e: e['configuration'].update(minimum_ranking_gain=0.),
    lambda e: e['configuration'].update(maximum_failure_increase=-1.),
    lambda e: e['configuration'].update(confidence=1.),
    lambda e: e['configuration'].update(objective_absolute_tolerance={'cost': 0.}),
    lambda e: e['configuration'].update(previous_production={'status': 'selected'}),
    lambda e: e['configuration'].update(previous_production={'status': 'typo'}),
    lambda e: e['metrics'].update(previous_production={}),
    lambda e: e.update(objective_definitions={}),
    lambda e: e.update(metrics=[]),
    lambda e: e['metrics'].update(intervals=[]),
])
def test_incomplete_or_contradictory_evidence_cannot_grant_admission(evidence_by_role, mutate):
    evidence = deepcopy(evidence_by_role['l2'])
    mutate(evidence)
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)


@pytest.mark.parametrize('role', ['l1', 'l2'])
def test_zero_cost_gain_is_not_demonstrated_advantage_even_at_zero_threshold(role):
    evidence = admission_evidence(role)
    config, rows = evidence['configuration'], evidence['records']
    config['minimum_cost_reduction'] = 0.
    for row in rows:
        row['learned']['wall_s'] = row['classical' if role == 'l1' else 'gds']['wall_s']
    metrics = (outer_metrics if role == 'l1' else benchmark_metrics)(rows, ranking(), evidence['objective_definitions'], config)
    assert not metrics['gates']['cost_improvement'] and not metrics['passed']
    evidence['metrics']['intervals'] = metrics['intervals']
    evidence['metrics']['gates']['cost_improvement'] = False
    evidence['metrics']['passed'] = False
    validate_gate_evidence(evidence)
    evidence['metrics']['gates']['cost_improvement'] = evidence['metrics']['passed'] = True
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)


def test_ranking_population_has_its_own_quota_not_physical_instance_quota():
    evidence = admission_evidence()
    evidence['metrics']['intervals']['ranking_accuracy']['families'] = 3
    assert evidence['metrics']['test_families'] == 2
    validate_gate_evidence(evidence)  # Three family means from four ranking pairs.


@pytest.mark.parametrize('role', ['l1', 'l2'])
def test_previous_model_requires_its_complete_independent_noninferiority_evidence(role):
    evidence = admission_evidence(role)
    config, rows, definitions = evidence['configuration'], evidence['records'], evidence['objective_definitions']
    config['previous_production'] = {'status': 'selected'}
    for row in rows:
        row['previous'] = deepcopy(row['classical' if role == 'l1' else 'gds'])
    evidence['metrics']['previous_production'] = regression_metrics(rows, ranking(), definitions, config, {'status': 'evaluated'})
    evidence['metrics']['gates']['previous_production_noninferiority'] = True
    validate_gate_evidence(evidence)
    evidence['metrics']['previous_production']['gates'] = {'fixture_only': True}
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        validate_gate_evidence(evidence)


@pytest.fixture
def admission(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path)
    planner = NS(artifact_store=store, project=store.create('admission'), run_directory=tmp_path / 'run')
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'code': 'fixture'})
    entry = ModelRegistryEntry(name='candidate', contract={'weights_sha256': 'weights', 'training_dataset_id': 'dataset'})
    return planner, entry


@pytest.mark.parametrize('role', ['l1', 'l2'])
def test_admission_and_runtime_read_only_summary_and_stream_full_result_hash(admission, monkeypatch, role):
    planner, entry = admission
    evidence = admission_evidence(role)
    benchmark = save_benchmark(planner, evidence)
    original = planner.artifact_store.read_artifact
    reads = []
    def read(project, reference):
        assert reference.role == 'benchmark-summary', 'Full records must not be loaded into memory'
        reads.append(reference.role)
        return original(project, reference)
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', read)
    record = approval.checked_benchmarks(planner, entry, {'benchmark': benchmark})['roles'][role]
    entry.set({'state': 'PRODUCTION', 'benchmark': {'roles': {role: record}}})
    config = evidence['configuration']['search_contract' if role == 'l1' else 'inference']
    assert approval.production_approval(planner, entry, role, config, definitions=evidence['objective_definitions']) is None
    assert reads == ['benchmark-summary', 'benchmark-summary']
    ref = benchmark.artifacts[0]
    path = planner.artifact_store.project_path(planner.project.name) / ref.relative_path
    path.write_bytes(b'x' * ref.size_bytes)
    assert approval.production_approval(planner, entry, role, config) == '0085_ARTIFACT_CORRUPTED'


def test_arbitrary_truthy_gates_are_rejected_even_when_saved_and_hashed(admission):
    planner, entry = admission
    evidence = admission_evidence()
    evidence['metrics']['gates'] = {'test_only': True}
    reference = publish_json(planner, 'fixture-benchmark-results', evidence)
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        publish_summary(planner, evidence, reference)
    benchmark = BenchmarkRun(name='invalid', **{key: evidence[key] for key in ('metrics', 'configuration', 'model_hash', 'dataset_hash')},
        provenance={'results_ref': reference.to_dict()})
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_REQUIRED'):
        approval.checked_benchmarks(planner, entry, {'benchmark': benchmark})
    benchmark.artifacts = [publish_json(planner, 'benchmark-summary', [])]
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        approval.checked_benchmarks(planner, entry, {'benchmark': benchmark})
    # Import path may contain a pre-existing malformed summary: do not trust producer validation alone.
    compact = publish_json(planner, 'benchmark-summary', {
        'schema_version': 'planner-benchmark-summary-1.0', **evidence, 'results_ref': reference.to_dict()})
    benchmark.artifacts = [compact]
    with pytest.raises(PlannerError, match='BENCHMARK_EVIDENCE_MISMATCH'):
        approval.checked_benchmarks(planner, entry, {'benchmark': benchmark})
    entry.set({'state': 'PRODUCTION', 'benchmark': {'roles': {'l2': {
        **evidence, 'results_ref': reference.to_dict(), 'summary_ref': compact.to_dict()}}}})
    assert approval.production_approval(planner, entry, 'l2', evidence['configuration']['inference']) == '0122_BENCHMARK_EVIDENCE_MISMATCH'


def test_failed_complete_benchmark_is_retained_but_cannot_promote(admission):
    planner, entry = admission
    evidence = admission_evidence(passed=False)
    benchmark = save_benchmark(planner, evidence)
    with pytest.raises(PlannerError, match='MODEL_BENCHMARK_FAILED'):
        approval.checked_benchmarks(planner, entry, {'benchmark': benchmark})


def test_l2_falls_back_before_loading_weights_or_building_graph_when_not_admitted(monkeypatch):
    from planner.plugins.training.graph_transformer.inference import engine as inference
    entry = ModelRegistryEntry(name='candidate', state='PRODUCTION', contract={'model_id': 'model'}, benchmark={'roles': {}})
    intent = NS(snapshot=NS(domain='laboratory', sandbox=False, config={}))
    def forbidden(*args, **kwargs):
        pytest.fail('Unapproved inference must not load weights or build graph')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    monkeypatch.setattr(inference, 'build_graph', forbidden)
    calls = []
    result = NS(diagnostics={})
    def baseline(value):
        calls.append(value)
        return result
    output = inference.infer_schedule(NS(), entry, intent, {'mode': 'teacher_assist'}, scheduler=NS(plan=baseline))
    assert output is result and calls == [intent]
    stats = output.diagnostics['learned']
    assert stats['fallback'] == {'used': True, 'reason': '1064_ROLE_BENCHMARK_REQUIRED'}
    assert stats['solver_calls'] == 1 and stats['predictions'] == []
    assert stats['ood']['status'] == 'not_evaluated_due_to_admission'
    assert stats['ood']['detected'] is None


@pytest.mark.parametrize('fraction', [True, float('nan'), 10**400])
def test_minimum_feasibility_requires_finite_fraction(fraction):
    with pytest.raises(PlannerError, match='BENCHMARK_CONFIG_INVALID'):
        minimum_feasibility({'minimum_structural_feasible_fraction': fraction})
