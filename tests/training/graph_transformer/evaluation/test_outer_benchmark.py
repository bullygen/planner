"""L1 benchmark на маленьких заданных фронтах: без обучения, астрометрии и SOAP."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.evaluation import outer_benchmark as outer
from training.graph_transformer.evaluation.benchmark_fixtures import (
    DEFINITIONS,
    FRONT,
    admission_evidence,
    configuration,
    ranking,
    records,
    save_benchmark,
)


def test_hypervolume_uses_min_max_signs_and_fixed_units():
    summary, outside = outer.front_summary(FRONT, DEFINITIONS, configuration())
    assert summary == {'cost': 2., 'science': 3., outer.HV_NAME: 2.}
    assert outside == 0
    assert outer.front_summary([], DEFINITIONS, configuration())[0] == {outer.HV_NAME: 0.}


def test_larger_hypervolume_does_not_compensate_critical_point_loss():
    learned = [{'objectives': {'cost': 1., 'science': .5}}, {'objectives': {'cost': 3.5, 'science': 10.}}]
    assert outer.front_summary(learned, DEFINITIONS, configuration())[0][outer.HV_NAME] > 2.
    assert not outer.front_covered(FRONT, learned, DEFINITIONS, {'cost': 0., 'science': 0.})
    rows = records()
    rows[0]['learned']['front'] = learned
    result = outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())
    assert not result['gates']['all_classical_fronts_covered'] and not result['passed']


def test_synthetic_paired_gates_and_family_independence():
    result = outer.outer_metrics(records(), ranking(), DEFINITIONS, configuration())
    assert result['passed'] and result['role'] == 'l1'
    assert result['intervals']['new_failure_probability']['interval'][1] > 0.
    rows = records()
    rows[1]['family_id'] = 'a'
    result = outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())
    assert not result['passed'] and result['test_families'] == 1


@pytest.mark.parametrize('field,value,gate', [
    ('cost_complete', False, 'complete_pair_timing'), ('false_feasible', 1, 'all_retained_plans_physically_checked')])
def test_missing_timing_or_false_physics_prevents_promotion(field, value, gate):
    rows = records()
    rows[0]['learned'][field] = value
    result = outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())
    assert not result['passed'] and not result['gates'][gate]


def test_no_screening_or_empty_front_is_not_learned_success():
    rows = records()
    for row in rows:
        row['learned']['screening_rounds'] = 0
    assert not outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())['passed']
    rows[0]['learned']['front'] = []
    assert not outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())['gates']['all_classical_fronts_covered']


def test_candidate_ood_is_counted_as_detected_fallback():
    rows = records()
    expected = outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration())
    rows[-1]['learned']['fallback'] = 'L1_CANDIDATE_OOD'
    assert outer.outer_metrics(rows, ranking(), DEFINITIONS, configuration()) == expected


@pytest.mark.parametrize('mutate', [
    lambda c: c['hypervolume']['scales'].update(cost=0.),
    lambda c: c['hypervolume']['reference_point'].update(science=float('nan')),
    lambda c: c.update(minimum_test_families=True),
    lambda c: c['split_limits'].update(test=5),
    lambda c: c['objective_absolute_tolerance'].update(science=-1.),
])
def test_configuration_rejects_invalid_predeclared_gates(mutate):
    config = configuration()
    outer.validate_configuration(config, DEFINITIONS)
    mutate(config)
    with pytest.raises(PlannerError, match='BENCHMARK_CONFIG_INVALID'):
        outer.validate_configuration(config, DEFINITIONS)


def test_role_approval_checks_artifact_versions_search_and_model(monkeypatch, tmp_path):
    from mission_planner.domain import BenchmarkRun, ModelRegistryEntry
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.plugins.training.graph_transformer.evaluation import approval
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    project = store.create('approval')
    planner = NS(project=project, artifact_store=store, run_directory=tmp_path / 'runs')
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'code': 'fixture'})
    config = configuration()
    config['search_contract'] = outer.outer_search_contract(config['learned_outer'], config['variables_by_family']['a'], config)
    entry = ModelRegistryEntry(name='weights-fixture', contract={'weights_sha256': 'weights', 'training_dataset_id': 'dataset'})
    evidence = admission_evidence('l1')
    benchmark = save_benchmark(planner, evidence)
    record = approval.checked_evidence(planner, entry, benchmark)
    entry.set({'state': 'PRODUCTION', 'benchmark': {'schema': 'model-approvals-1.0', 'roles': {'l1': record}}})
    assert approval.production_approval(planner, entry, 'l1', config['search_contract']) is None
    assert approval.production_approval(planner, entry, 'l1', config['search_contract'], definitions={**DEFINITIONS, 'new': {}}) == 'PRODUCTION_OBJECTIVES_NOT_BENCHMARKED'
    assert approval.production_approval(planner, entry, 'l2', {}) == 'ROLE_BENCHMARK_REQUIRED'
    assert approval.production_approval(planner, entry, 'l1', dict(config['search_contract'], population=8)) == 'PRODUCTION_SEARCH_NOT_BENCHMARKED'
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'code': 'changed'})
    assert approval.production_approval(planner, entry, 'l1', config['search_contract']) == 'PRODUCTION_BENCHMARK_STALE'
    entry.benchmark['roles']['l1']['metrics']['passed'] = False
    assert approval.production_approval(planner, entry, 'l1', config['search_contract']) == 'BENCHMARK_EVIDENCE_MISMATCH'


def test_public_promotion_keeps_independent_roles(monkeypatch, tmp_path):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import BenchmarkRun, ModelRegistryEntry
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.plugins.training.graph_transformer.evaluation import approval
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    project = store.create('promotion')
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run')
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'code': 'fixture'})
    entry = ModelRegistryEntry(name='fixture', contract={'weights_sha256': 'w', 'training_dataset_id': 'd'})
    project.add_item(entry)
    for role in ('l1', 'l2'):
        evidence = admission_evidence(role, model_hash='w', dataset_hash='d')
        project.add_item(save_benchmark(planner, evidence, name=role))
    validated = planner.promote_model(entry, state='VALIDATED', benchmarks=['l1', 'l2'])
    production = planner.promote_model(validated, state='PRODUCTION', benchmarks=['l1', 'l2'])
    assert production.state == 'PRODUCTION' and set(production.benchmark['roles']) == {'l1', 'l2'}
    assert entry.state == 'EXPERIMENTAL'


def test_two_tiny_outer_searches_use_real_gds_l3_and_fake_science_without_torch(monkeypatch, tmp_path):
    """Одна цель, два поколения по 4; геометрия аналитическая, L4/модель — doubles."""
    import sys

    from antenna.test_antenna_state import checked_plan

    import mission_planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.registry import engine_spec
    from mission_planner.domain import (
        ExperimentIntent,
        ModelRegistryEntry,
        ScienceEvaluation,
        SyntheticDataset,
    )
    from mission_planner.storage.local_project_store import ProjectStore
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    parent = checked_plan(monkeypatch)
    parent.scenario.config['sources'][0].update(ra_rad=0., dec_rad=0.)
    parent.scenario.config['gds'] = {'iterations': 30, 'restarts': 1, 'repair_steps': 20, 'seed': 42}
    parent.scenario.config['objectives'] = [dict(name=key, source='science', metric=key, **value) for key, value in DEFINITIONS.items()]
    parent.scenario.profile.observation, parent.scenario.profile.science = 'eop', 'fisher'
    intent = ExperimentIntent(name='fixture-intent', scenario=parent.scenario, goals=parent.goals)
    store = ProjectStore(tmp_path / 'data')
    project = store.create('search')
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run')
    class Observation:
        SCENARIOS = ('antennaarray',)
        def __init__(self):
            self.spec = engine_spec(type(self), 'observation', 'eop')
        def generate(self, execution, seed):
            from mission_planner.domain.plans import schedule_hash
            return SyntheticDataset(name='fixture', scenario=execution.schedule.scenario,
                                    schedule_hash=schedule_hash(execution.schedule),
                                    records=[{'start': execution.executed_actions[0].start_s}], fidelity='test-double')
        def exposure_actions(self, schedule):
            return [a.name for a in schedule.actions]
    class Science:
        SCENARIOS = ('antennaarray',)
        def __init__(self):
            self.spec = engine_spec(type(self), 'science', 'fisher')
        def infer(self, data):
            return ScienceEvaluation(name='fixture', metrics={'cost': data.records[0]['start'], 'science': 3.},
                                     metric_units={'cost': 's', 'science': '1'})
    planner.registry.engines[('observation', 'eop')] = Observation()
    planner.registry.engines[('science', 'fisher')] = Science()
    entry = ModelRegistryEntry(name='fixture-model', contract={'weights_sha256': 'fake',
        'trained_stages': ['simulator_value_training'], 'regression_heads': ['objective:cost', 'objective:science'],
        'head_label_sources': {name: {'trained':True} for name in ('objective:cost', 'objective:science')}})
    project.add_item(entry)
    bundle = NS(contract=entry.contract, ood=lambda *args, **kwargs: {'detected': False})
    predictions = []
    def predict(bundle, candidate, plan, graph, **kwargs):
        assert kwargs['role'] == 'l1_values'
        predictions.append(plan.name)
        return {'metrics': {'objective:cost': plan.actions[0].start_s, 'objective:science': 3.}}
    monkeypatch.setitem(sys.modules, 'mission_planner.plugins.training.graph_transformer.inference.engine', NS(ModelBundle=lambda *args: bundle, value_prediction=predict))
    config = configuration()
    variables = [{'kind': 'preferred_start', 'goal_id': 'scan', 'bounds': [12., 16.]}]
    first = outer.run_method(planner, entry, bundle, intent, variables, config, tmp_path / 'classical', 'classical')
    learned = outer.run_method(planner, entry, bundle, intent, variables, config, tmp_path / 'learned', 'learned')
    assert first['front'] and learned['front'] and not learned['false_feasible']
    assert learned['screening_rounds'] == 1 and learned['cost_complete']
    from mission_planner.plugins.training.core.storage import iter_records
    summaries = list(iter_records(planner, learned['execution_summaries_ref']))
    assert len(summaries) == learned['measured_execution']['plans'] == learned['evaluated']
    assert learned['measured_execution']['fully_feasible_plan_rate'] == 1.
    assert all(row['gds']['transition_provider_calls'] > 0 for row in summaries)
    assert all(row['gds']['actual_restarts'] == 0 for row in summaries)
    # В сумму входят также структурные GDS планы screening, не попавшие в L3.
    assert learned['gds']['compiled_problems'] == len(summaries) + len(predictions) and learned['gds']['complete']
    assert all(row['science_metrics']['science'] == 3. for row in summaries)
    (tmp_path / 'learned/method-result.json').unlink()
    resumed = outer.run_method(planner, entry, bundle, intent, variables, config, tmp_path / 'learned', 'learned')
    assert not resumed['cost_complete'] and resumed['front'] == learned['front']
    assert resumed['gds']['compiled_problems'] == 0  # Кэш не выдаётся за новые вызовы GDS.
    monkeypatch.setattr(outer.OuterOptimizer, 'optimize', lambda *args, **kwargs: pytest.fail('completed search reran'))
    assert outer.run_method(planner, entry, bundle, intent, variables, config, tmp_path / 'learned', 'learned') == resumed


def test_public_benchmark_selects_holdouts_and_publishes_role_evidence(monkeypatch, tmp_path):
    import sys

    from antenna.test_antenna_state import checked_plan

    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import DatasetManifest, ExperimentIntent, ModelRegistryEntry
    from mission_planner.plugins.training.core.storage import publish_json, publish_records, read_json
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path / 'data')
    project = store.create('benchmark')
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run')
    parent = checked_plan(monkeypatch)
    parent.scenario.config['objectives'] = [dict(name=key, source='science', metric=key, **value) for key, value in DEFINITIONS.items()]
    intent = ExperimentIntent(name='fixture', scenario=parent.scenario, goals=parent.goals)
    from mission_planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    indexed = []
    for family, split in [('train-only', 'train'), ('a', 'test'), ('b', 'test'), ('ood', 'ood_test')]:
        reference = publish_json(planner, 'fixture-instance', build_instance(planner, intent, instance_id=family, family_id=family, split=split))
        indexed.append(dict(instance_id=family, family_id=family, split=split, reference=reference.to_dict()))
    index, _ = publish_records(planner, 'instances-index', indexed)
    dataset = DatasetManifest(name='fixture-data', manifest={'dataset_id': 'd'}, artifacts=[index])
    entry = ModelRegistryEntry(name='fixture-model', contract={'weights_sha256': 'w', 'training_dataset_id': 'd',
                                                            'trained_stages': ['simulator_value_training']})
    project.add_item(dataset)
    project.add_item(entry)
    monkeypatch.setitem(sys.modules, 'mission_planner.plugins.training.graph_transformer.inference.engine', NS(ModelBundle=lambda *args: NS()))
    monkeypatch.setattr(outer, 'software_manifest', lambda **kwargs: {'code': 'fixture'})
    monkeypatch.setattr(outer, 'ranking_benchmark', lambda *args: ranking())
    monkeypatch.setattr(outer, 'evaluate_model_diagnostics', lambda *args, **kwargs: {'measured_test_family_coverage': True, 'fixture': True})
    calls = []
    by_family = {row['family_id']: row for row in records()}
    def method(planner, entry, bundle, intent, variables, config, directory, name):
        calls.append((directory.parent.name, name))
        return deepcopy(by_family[directory.parent.name][name])
    monkeypatch.setattr(outer, 'run_method', method)
    result = planner.benchmark(entry, dataset=dataset.name, configuration=configuration())
    assert result.configuration['role'] == 'l1' and result.metrics['passed']
    assert len(calls) == 6 and not any(family == 'train-only' for family, _ in calls)
    evidence = read_json(planner, result.provenance['results_ref'])
    assert evidence['configuration'] == result.configuration
    assert evidence['objective_definitions']['cost']['unit'] == 's'
    assert evidence['metrics'] == result.metrics


def test_l2_production_approval_cannot_enable_l1_or_load_weights(monkeypatch, tmp_path):
    import sys

    from mission_planner.domain import ModelRegistryEntry
    from mission_planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    entry = ModelRegistryEntry(name='fixture', state='PRODUCTION', benchmark={'roles': {'l2': {'fixture': True}}})
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.domain import MissionProject
    from mission_planner.integration import EngineContext
    project = MissionProject(name='role-gate'); project.add_item(entry)
    registry = EngineRegistry(context=EngineContext(project=project))
    planner = registry.context
    intent = NS(scenario=NS(sandbox=False, config={'learned_outer': {'model_entry': entry.name}}))
    def forbidden(*args, **kwargs):
        pytest.fail('unapproved model weights loaded')
    monkeypatch.setitem(sys.modules, 'mission_planner.plugins.training.graph_transformer.inference.engine', NS(ModelBundle=forbidden, value_prediction=forbidden))
    monkeypatch.setattr(outer.OuterOptimizer, 'optimize', lambda *args, **kwargs: {'baseline': True})
    result = LearnedOuterOptimizer(planner).optimize(intent, [{'kind': 'duration'}], forbidden, tmp_path)
    assert result == {'baseline': True, 'learned_fallback': 'ROLE_BENCHMARK_REQUIRED'}
