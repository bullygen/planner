"""Два заданных test families и один OOD: контракт evidence, не научный benchmark."""

from copy import deepcopy

DEFINITIONS = {'cost': {'direction': 'min', 'unit': 's'}, 'science': {'direction': 'max', 'unit': '1'}}
FRONT = [{'objectives': {'cost': 2., 'science': 1.}}, {'objectives': {'cost': 3., 'science': 3.}}]


def configuration():
    return {'role': 'l1', 'confidence': .95, 'minimum_test_families': 2, 'max_instances': 3,
            'max_ranking_pairs': 4, 'maximum_failure_increase': 1., 'minimum_cost_reduction': .1,
            'minimum_ranking_gain': .1, 'generations': 2, 'population': 4,
            'minimum_structural_feasible_fraction': 1.,
            'split_limits': {'test': 2, 'ood_test': 1}, 'objective_absolute_tolerance': {'cost': 0., 'science': 0.},
            'hypervolume': {'reference_point': {'cost': 4., 'science': 0.}, 'scales': {'cost': 2., 'science': 1.}, 'absolute_tolerance': 0.},
            'learned_outer': {'offspring_multiplier': 2, 'exploration_fraction': .25, 'ood_range_tolerance': 0.},
            'variables_by_family': {key: [{'kind': 'preferred_start', 'goal_id': 'fixture', 'bounds': [0., 2.]}] for key in ('a', 'b', 'ood')},
            'ranking_preference': {'objective:science': 1.}}


def records():
    return [{'family_id': family, 'split': split,
             'classical': {'front': deepcopy(FRONT), 'wall_s': 2., 'full_native_calls': 0, 'cost_complete': True, 'screening_rounds': 0, 'gds': {'complete': True, 'native_counts_complete': True}},
             'learned': {'front': deepcopy(FRONT), 'wall_s': 1., 'full_native_calls': 0, 'cost_complete': True,
                         'screening_rounds': 0 if split == 'ood_test' else 1, 'fallback': '0562_L1_INPUT_OOD' if split == 'ood_test' else None, 'gds': {'complete': True, 'native_counts_complete': True}}}
            for family, split in [('a', 'test'), ('b', 'test'), ('ood', 'ood_test')]]


def ranking():
    return {'family_accuracy': {'a': 1., 'b': 1.}, 'pairs': 4}



def admission_evidence(role='l2', *, model_hash='weights', dataset_hash='dataset', versions=None, passed=True):
    """Полные штатные gates из готовых исходов; физика и модель не запускаются."""
    from planner.plugins.training.graph_transformer.evaluation.benchmark import benchmark_metrics
    from planner.plugins.outer.optimization.learned import outer_search_contract
    from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import outer_metrics
    config = configuration()
    config['role'] = role
    config['previous_production'] = {'status': 'not_available', 'role': role}
    config['inference'] = {'mode': 'teacher_assist'}
    config['search_contract'] = outer_search_contract(config['learned_outer'], config['variables_by_family']['a'], config)
    rows = records()
    if role == 'l1':
        metrics = outer_metrics(rows, ranking(), DEFINITIONS, config)
    else:
        rows = [{'family_id': family, 'split': split,
                 'gds': {'structural_feasible': True, 'simulation_success': True,
                         'objectives': {'cost': 2., 'science': 3.}, 'wall_s': 2., 'full_native_calls': 0},
                 'learned': {'structural_feasible': True, 'simulation_success': True,
                             'objectives': {'cost': 2., 'science': 3.}, 'wall_s': 1., 'full_native_calls': 0,
                             'search': {'fallback': {'used': split == 'ood_test'}, 'ood': {'detected': split == 'ood_test'}}}}
                for family, split in [('a', 'test'), ('b', 'test'), ('ood', 'ood_test')]]
        metrics = benchmark_metrics(rows, ranking(), DEFINITIONS, config)
    metrics['model_diagnostics'] = {'measured_test_family_coverage': passed}
    metrics['previous_production'] = {'status': 'not_available'}
    metrics['gates'].update(measured_model_diagnostics=passed, complete_gds_diagnostics=True)
    metrics['passed'] = all(metrics['gates'].values())
    return {'records': rows, 'model_hash': model_hash, 'dataset_hash': dataset_hash,
            'versions': versions if versions is not None else {'code': 'fixture'},
            'configuration': config, 'metrics': metrics, 'objective_definitions': deepcopy(DEFINITIONS)}


def save_benchmark(planner, evidence, *, name='fixture'):
    """Полный CAS результат и компактный summary, как у штатного producer."""
    from planner.domain import BenchmarkRun
    from planner.plugins.training.core.storage import publish_json
    from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
        publish_summary,
    )
    reference = publish_json(planner, 'fixture-benchmark-results', evidence)
    summary = publish_summary(planner, evidence, reference)
    return BenchmarkRun(name=name, **{key: evidence[key] for key in ('model_hash', 'dataset_hash', 'configuration', 'metrics')},
                        artifacts=[reference, summary], provenance={'results_ref': reference.to_dict()})


def benchmark_for_training(planner, run, *, role='l2', passed=True, versions=None):
    """Заданные исходы для тестов контрактов; не оценка качества обученной модели."""
    from planner.runtime.provenance import software_manifest
    from planner.plugins.training.core.storage import by_role, read_json
    contract = read_json(planner, by_role(run, 'model-contract'))
    evidence = admission_evidence(role, model_hash=contract['weights_sha256'],
        dataset_hash=contract['training_dataset_id'],
        versions=software_manifest(planner=planner) if versions is None else versions, passed=passed)
    return save_benchmark(planner, evidence, name='literal-benchmark-' + role)


def register_with_literal_benchmark(planner, run):
    """Узкая проверка регистрации с искусственными gates, без запуска benchmark."""
    return planner.register_model(run, benchmarks=[benchmark_for_training(planner, run)])

__test__ = False
