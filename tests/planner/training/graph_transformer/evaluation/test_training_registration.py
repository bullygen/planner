"""Training §§34/48: benchmark перед реестром; opaque weights, без обучения/физики."""

import pytest

from planner.domain import ModelRegistryEntry
from planner.plugins.training.core.storage import by_role
from planner.plugins.training.graph_transformer.model.model_artifacts import (
    candidate_from_training,
    resolve_candidate,
)
from tests.planner.training.graph_transformer.evaluation.benchmark_fixtures import benchmark_for_training
from tests.planner.training.graph_transformer.model.test_model_contract import registry_fixture


def test_preparing_candidate_checks_artifacts_without_registration(registry_fixture):
    planner, make_run = registry_fixture
    run = make_run(); original = run.to_dict(); project = planner.project.to_dict()
    candidate = candidate_from_training(planner, run)
    assert candidate.contract['weights_sha256'] == by_role(run, 'model-weights').sha256
    assert resolve_candidate(planner, run).to_dict() == candidate.to_dict()
    assert run.to_dict() == original and planner.project.to_dict() == project
    with pytest.raises(Exception, match='MODEL_ENTRY_REQUIRED'):
        resolve_candidate(planner, None)


@pytest.mark.parametrize('case,code', [
    ('absent', '0129_BENCHMARK_REQUIRED'), ('empty', '0129_BENCHMARK_REQUIRED'),
    ('ambiguous', '0129_BENCHMARK_REQUIRED'), ('wrong_type', '0129_BENCHMARK_REQUIRED'),
    ('failed', '0695_MODEL_BENCHMARK_FAILED'), ('weights', '0125_BENCHMARK_MODEL_MISMATCH'),
    ('dataset', '0125_BENCHMARK_MODEL_MISMATCH'), ('versions', '0134_BENCHMARK_VERSION_MISMATCH'),
    ('changed_summary', '0122_BENCHMARK_EVIDENCE_MISMATCH'), ('duplicate_role', '0130_BENCHMARK_ROLE_DUPLICATE'),
    ('corrupt_results', '0085_ARTIFACT_CORRUPTED')])
def test_registration_needs_intact_successful_benchmark(registry_fixture, case, code):
    planner, make_run = registry_fixture
    run = make_run()
    result = benchmark_for_training(planner, run, passed=case != 'failed',
                                    versions={'old': 'code'} if case == 'versions' else None)
    attrs = {'benchmark': result}
    if case == 'absent': attrs = {}
    elif case == 'empty': attrs = {'benchmarks': []}
    elif case == 'ambiguous': attrs['benchmarks'] = [result]
    elif case == 'wrong_type': attrs['benchmark'] = run
    elif case == 'weights': result.model_hash = '0'*64
    elif case == 'dataset': result.dataset_hash = '0'*64
    elif case == 'changed_summary': result.metrics['passed'] = False
    elif case == 'duplicate_role': attrs = {'benchmarks': [result, result.clone()]}
    elif case == 'corrupt_results':
        ref = by_role(result, 'fixture-benchmark-results')
        path = planner.artifact_store.project_path(planner.project.name)/ref.relative_path
        path.write_bytes(b'x'*ref.size_bytes)
    before = planner.project.to_dict()
    with pytest.raises(Exception, match=code):
        planner.register_model(run, **attrs)
    assert planner.project.to_dict() == before
    assert not any(isinstance(item, ModelRegistryEntry) for item in planner.project.get_items())


def test_registration_accepts_two_roles_and_keeps_explicit_promotion(registry_fixture):
    planner, make_run = registry_fixture
    run = make_run()
    comparisons = [benchmark_for_training(planner, run, role=role) for role in ('l1','l2')]
    for comparison in comparisons: planner.project.add_item(comparison)
    entry = planner.register_model(run, benchmarks=[comparison.name for comparison in comparisons])
    assert entry.state == 'EXPERIMENTAL'
    assert set(entry.benchmark['roles']) == {'l1', 'l2'}
    validated = planner.promote_model(entry, state='VALIDATED', benchmarks=comparisons)
    assert validated.state == 'VALIDATED' and entry.state == 'EXPERIMENTAL'


def test_collect_can_use_training_run_without_registering_it(registry_fixture, monkeypatch):
    from planner.domain import TeacherPlans, TrainingInstances
    from planner.plugins.training.graph_transformer.workflow import aggregation
    planner, make_run = registry_fixture
    run = make_run(); planner.project.add_item(run)
    def collect(context, instances, entries, configuration):
        assert entries[0].contract['training_run_id'] == candidate_from_training(context, run).contract['training_run_id']
        assert not any(isinstance(item, ModelRegistryEntry) for item in context.project.get_items())
        return TeacherPlans(name='collected', instances_ref=by_role(run, 'dataset-manifest'))
    monkeypatch.setattr(aggregation, 'collect_model_plans', collect)
    assert isinstance(planner.collect_model_plans(TrainingInstances(name='fixture'), models=[run.name], configuration={}), TeacherPlans)
