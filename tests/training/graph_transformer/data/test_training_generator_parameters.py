"""Training §47: диапазоны до/после фабрики на двух буквальных малых задачах.

Нет настоящих приборных генераторов, solver, SOAP, обучения или каталогов.
"""

from copy import deepcopy

import numpy as np
import pytest

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate
from mission_planner.domain import Goals, ObservationGoal, ScenarioGeneratorConfig
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records
from mission_planner.plugins.training.graph_transformer.data import production as dataset
from mission_planner.plugins.training.graph_transformer.data.generation import (
    apply_parameters,
    draw_parameters,
    generation_size,
)
from mission_planner.plugins.training.graph_transformer.data.instance_contract import read_instance
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain, input_factory


def configuration():
    return {'max_instances': 2, 'families': [{
        'family_id': 'literal-family', 'split': 'train', 'seed': 11, 'instances': 2,
        'scenario': 'laboratory-example', 'options': {'N': 2},
        'parameters': [
            {'target': 'options', 'path': ['N'], 'distribution': 'uniform_integer', 'bounds': [2, 3]},
            {'path': ['initial_temperature_k'], 'bounds': [10., 20.]},
            {'path': ['capacity', 'samples'], 'distribution': 'uniform_integer', 'bounds': [4, 5]},
        ]}]}


def test_factory_receives_integer_size_and_config_draws_survive_public_save(input_factory, monkeypatch, tmp_path):
    planner, make = input_factory
    template, _ = make()
    original_template = deepcopy(template.to_dict())
    calls = []
    def factory(*, seed, N):
        assert type(N) is int and 2 <= N <= 3
        calls.append((seed, N))
        result = template.clone()
        result.seed = result.scenario.seed = seed
        result.goals = Goals(name='goals')
        for i in range(N):
            result.goals.add(ObservationGoal(name=f'sample-{i}', target_id=f'target-{i}', kind='sample', duration_s=1.))
        return result
    planner.registry.plugins = (ApplicationPlugin(name='custom', training_domains={'laboratory': LaboratoryDomain()},
        examples={'laboratory-example': ExampleTemplate(title='fixture', factory=factory, instruction='fixture')}),)
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': '1'})
    config = configuration()
    source = planner.configure(planner.project, entity=ScenarioGeneratorConfig(
        name='ranges-v1', config={'generation': config}).to_dict())
    before = source.to_dict()
    output = planner.generate_training_instances(source)
    records = [read_instance(planner, row['reference']) for row in iter_records(planner, by_role(output, 'instances-index'))]
    assert len(records) == len(calls) == 2
    for record, (seed, N) in zip(records, calls):
        draws = record['sampled_parameters']
        assert record['seed'] == seed and len(record['goals']) == N
        assert record['graph']['goal_ids'] == [goal['name'] for goal in record['goals']]
        assert draws[0] == {'target': 'options', 'path': ['N'], 'bounds': [2, 3],
                            'value': N, 'distribution': 'uniform_integer_design_range'}
        assert record['initial_state']['temperature_k'] == draws[1]['value']
        assert 10 <= draws[1]['value'] < 20 and draws[1]['distribution'] == 'uniform_design_range'
        assert record['resources']['capacity']['samples'] == draws[2]['value']
        assert type(draws[2]['value']) is int and 4 <= draws[2]['value'] <= 5
    assert source.to_dict() == before and template.to_dict() == original_template
    repeated = planner.generate_training_instances(source)
    assert by_role(repeated, 'instances-index').sha256 == by_role(output, 'instances-index').sha256
    assert calls[:2] == calls[2:]
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    restored = store.open(planner.project.name)
    assert restored.get_item(source.name).to_dict() == before
    archive = store.export_bundle(planner.project.name, tmp_path / 'ranges.tar.gz')
    copied = store.import_bundle('ranges-copy', archive)
    assert copied.get_item(source.name).config['generation'] == config
    # Фактические draws и конечный физический input также переносятся.
    from types import SimpleNamespace
    context = SimpleNamespace(project=copied, artifact_store=store)
    restored_rows = list(iter_records(context, by_role(copied.get_item(output.name), 'instances-index')))
    assert [read_instance(context, row['reference']) for row in restored_rows] == records


@pytest.mark.parametrize('value', [-(2**63), 2**63 - 1, 0, 3])
def test_integer_singleton_endpoints_keep_exact_json_int(value):
    config = configuration()
    family = config['families'][0]
    family['parameters'] = [{'target': 'options', 'path': ['N'], 'distribution': 'uniform_integer', 'bounds': [value, value]}]
    generation_size(config)
    draws = draw_parameters(family, np.random.default_rng(1))
    assert type(draws[0]['value']) is int and draws[0]['value'] == value


def test_continuous_defaults_keep_existing_seed_sequence():
    family = {'parameters': [{'path': ['temperature'], 'bounds': [10., 20.]},
                             {'path': ['temperature2'], 'bounds': [30., 40.]}]}
    first, previous = np.random.default_rng(17), np.random.default_rng(17)
    assert int(first.integers(0, 2**31-1)) == int(previous.integers(0, 2**31-1))
    draws = draw_parameters(family, first)
    assert [draw['value'] for draw in draws] == [float(previous.uniform(10., 20.)), float(previous.uniform(30., 40.))]
    assert int(first.integers(0, 2**31-1)) == int(previous.integers(0, 2**31-1))


def test_draws_are_one_scalar_per_parameter_and_integer_bounds_are_inclusive():
    class ScalarRng:
        def uniform(self, low, high):
            assert (low, high) == (10., 20.)
            return 12.5
        def integers(self, low, high, *, endpoint):
            assert endpoint is True
            return high
    family = configuration()['families'][0]
    original = deepcopy(family)
    draws = draw_parameters(family, ScalarRng())
    assert [row['value'] for row in draws] == [3, 12.5, 5]
    assert family == original
    assert apply_parameters(family['options'], draws, 'options') == {'N': 3}
    assert family['options'] == {'N': 2}


@pytest.mark.parametrize('damage', [
    'unknown_field', 'unknown_target', 'unknown_distribution', 'missing_path', 'empty_path', 'bool_path',
    'negative_index', 'integer_float_bounds', 'integer_bool_bounds', 'integer_overflow', 'reverse_bounds',
    'nan_bounds', 'infinite_width', 'bad_bounds', 'parameters_object', 'parameter_scalar',
    'missing_option', 'nonnumeric_option', 'bool_option', 'options_with_intent', 'missing_intent_config',
    'duplicate', 'overlap',
])
def test_bad_range_in_last_family_fails_before_any_factory_or_artifact(input_factory, monkeypatch, damage):
    planner, make = input_factory
    intent, _ = make()
    config = configuration()
    family = deepcopy(config['families'][0])
    family['family_id'] = 'bad-last'
    config['families'].append(family)
    config['max_instances'] = 4
    item = family['parameters'][0]
    if damage == 'unknown_field': item['heuristic'] = 'round'
    elif damage == 'unknown_target': item['target'] = 'project'
    elif damage == 'unknown_distribution': item['distribution'] = 'rounded_gaussian'
    elif damage == 'missing_path': del item['path']
    elif damage == 'empty_path': item['path'] = []
    elif damage == 'bool_path': item['path'] = [True]
    elif damage == 'negative_index': item['path'] = [-1]
    elif damage == 'integer_float_bounds': item['bounds'] = [2., 3.]
    elif damage == 'integer_bool_bounds': item['bounds'] = [True, 3]
    elif damage == 'integer_overflow': item['bounds'] = [2**63, 2**63]
    elif damage == 'reverse_bounds': item['bounds'] = [3, 2]
    elif damage == 'nan_bounds': item['bounds'] = [float('nan'), 3]
    elif damage == 'infinite_width': item.update(distribution='uniform', bounds=[-1e308, 1e308])
    elif damage == 'bad_bounds': item['bounds'] = [2]
    elif damage == 'parameters_object': family['parameters'] = {}
    elif damage == 'parameter_scalar': family['parameters'] = [12]
    elif damage == 'missing_option': del family['options']['N']
    elif damage == 'nonnumeric_option': family['options']['N'] = '2'
    elif damage == 'bool_option': family['options']['N'] = True
    elif damage == 'options_with_intent': family['intent'] = intent.to_dict()
    elif damage == 'missing_intent_config':
        family['intent'] = {}; family['parameters'] = family['parameters'][1:]
    elif damage == 'duplicate': family['parameters'].append(deepcopy(item))
    elif damage == 'overlap': family['parameters'].append({**item, 'path': ['N', 'child']})
    def forbidden(*a, **k):
        pytest.fail('Invalid ranges must fail before generation or publishing')
    monkeypatch.setattr(planner.registry, 'make_example', forbidden)
    monkeypatch.setattr(dataset, 'software_manifest', forbidden)
    monkeypatch.setattr(dataset, 'publish_records', forbidden)
    response = planner.generate_training_instances(ScenarioGeneratorConfig(name='invalid', config={'generation': config}),
                                                   raise_on_error=False)
    assert not response['status'] and 'TRAINING_GENERATOR_INVALID' in response['error']


def test_paths_through_lists_are_explicit_and_never_create_fields():
    source = {'detectors': [{'capacity': 5}]}
    draw = {'target': 'config', 'path': ['detectors', 0, 'capacity'], 'value': 7}
    assert apply_parameters(source, [draw], 'config') == {'detectors': [{'capacity': 7}]}
    assert source == {'detectors': [{'capacity': 5}]}
    for path in (['detectors', '0', 'capacity'], ['detectors', 1, 'capacity'], ['missing']):
        with pytest.raises(PlannerError, match='TRAINING_GENERATOR_INVALID'):
            apply_parameters(source, [{**draw, 'path': path}], 'config')


def test_owned_instance_does_not_copy_unrelated_payload():
    class NoCopy:
        def __deepcopy__(self, memo):
            pytest.fail('An owned instance must not duplicate unrelated payload')
    source = {'capacity': 5, 'unrelated': NoCopy()}
    draw = {'target': 'config', 'path': ['capacity'], 'value': 7}
    assert apply_parameters(source, [draw], 'config', copy_inputs=False) is source
    assert source['capacity'] == 7
