"""Training §22: арифметика конфигурации и запрет ошибочного старта, без датасета."""

from copy import deepcopy

import pytest

from planner.domain import ScenarioGeneratorConfig
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.data.generation import generation_size
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory


def configuration():
    return {'max_instances': 200_000, 'families': [
        {'family_id': 'train-family', 'split': 'train', 'instances': 150_000, 'seed': 1},
        {'family_id': 'validation-family', 'split': 'validation', 'instances': 20_000, 'seed': 2},
        {'family_id': 'test-family', 'split': 'test', 'instances': 20_000, 'seed': 3},
        {'family_id': 'ood-family', 'split': 'ood_test', 'instances': 10_000, 'seed': 4}]}


def test_volume_is_exact_configuration_arithmetic_without_enumerating_instances():
    config = configuration()
    original = deepcopy(config)
    result = generation_size(config)
    assert result['instance_count'] == 200_000
    assert result['split_counts'] == {'train': 150_000, 'validation': 20_000, 'test': 20_000, 'ood_test': 10_000}
    assert result['family_counts'] == {row['family_id']: row['instances'] for row in config['families']}
    assert config == original
    config['max_instances'] = config['families'][0]['instances'] = 10**12
    config['families'] = config['families'][:1]
    assert generation_size(config)['instance_count'] == 10**12  # Число, не фактически созданные задачи.


@pytest.mark.parametrize('field', ['max_instances', 'instances', 'seed'])
@pytest.mark.parametrize('value', [True, 1.5, '2', None, -1])
def test_noninteger_or_negative_counts_are_rejected_before_generator(input_factory, monkeypatch, field, value):
    from planner.plugins.training.graph_transformer.data import production as dataset
    planner, _ = input_factory
    config = configuration()
    if field == 'max_instances': config[field] = value
    else: config['families'][-1][field] = value  # Даже ошибка последнего family проверяется до первого.
    def forbidden(*args, **kwargs): pytest.fail('Generation and artifact publication must not start')
    monkeypatch.setattr(planner.registry, 'make_example', forbidden)
    monkeypatch.setattr(dataset, 'software_manifest', forbidden)
    monkeypatch.setattr(dataset, 'publish_records', forbidden)
    before = planner.project.to_dict()
    response = planner.generate_training_instances(ScenarioGeneratorConfig(name='invalid', config={'generation': config}),
                                                   raise_on_error=False)
    assert not response['status'] and any(code in response['error'] for code in ('1517_TRAINING_BUDGET', '1532_TRAINING_GENERATOR_INVALID'))
    assert planner.project.to_dict() == before


@pytest.mark.parametrize('damage', ['over_budget', 'zero_limit', 'zero_count', 'empty', 'not_list',
                                    'not_object', 'blank_id', 'duplicate_id', 'unknown_split', 'missing_seed'])
def test_invalid_family_layout_and_budgets_fail_explicitly(damage):
    config = configuration()
    if damage == 'over_budget': config['max_instances'] -= 1
    if damage == 'zero_limit': config['max_instances'] = 0
    if damage == 'zero_count': config['families'][0]['instances'] = 0
    if damage == 'empty': config['families'] = []
    if damage == 'not_list': config['families'] = {}
    if damage == 'not_object': config['families'][0] = None
    if damage == 'blank_id': config['families'][0]['family_id'] = ''
    if damage == 'duplicate_id': config['families'][1]['family_id'] = config['families'][0]['family_id']
    if damage == 'unknown_split': config['families'][0]['split'] = 'unknown'
    if damage == 'missing_seed': del config['families'][-1]['seed']
    with pytest.raises(PlannerError, match='TRAINING_'):
        generation_size(config)

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
