"""Training §§33–34: небольшие JSON/opaque weights; нет обучения и симуляции."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.model.contracts import (
    build_model_contract,
    validate_model_contract,
)
from tests.fixtures.benchmark import register_with_literal_benchmark
from tests.fixtures.training import complete_contract, contract_inputs


def test_producer_returns_complete_independent_contract_without_training():
    manifest, _, arguments = contract_inputs()
    original = deepcopy((manifest, arguments))
    contract = build_model_contract(manifest, **arguments)
    assert validate_model_contract(contract) == contract
    contract['normalization']['node']['scale'][0] = 2.
    contract['simulator_requirements']['engines'][0]['scenarios'].append('changed')
    assert (manifest, arguments) == original
    assert contract['hard_constraints_external'] is contract['final_validation_required'] is True
    assert contract['ood_policy'] == 'fallback_to_gds'


def test_required_contract_metadata_is_rejected_when_missing():
    required = {
        'schema_version', 'model_id', 'role', 'architecture', 'architecture_parameters', 'parameter_count',
        'input_schema', 'action_schema', 'output_heads', 'regression_heads', 'trained_stages',
        'checkpoint_selection', 'hard_constraints_external', 'supported_scenarios', 'domain_versions',
        'training_dataset_id', 'training_run_id', 'weights_sha256', 'simulator_requirements',
        'normalization', 'target_normalization', 'type_vocabulary', 'constraint_types', 'versions',
        'ood_policy', 'final_validation_required', 'head_label_sources', 'inference_modes',
    }
    with pytest.raises(PlannerError, match='0698_MODEL_CONTRACT_INVALID') as error:
        validate_model_contract({})
    assert sorted(error.value.details['paths']) == [[key] for key in sorted(required)]
    contract = complete_contract()
    del contract['model_id']
    with pytest.raises(PlannerError, match='0698_MODEL_CONTRACT_INVALID') as error:
        validate_model_contract(contract)
    assert error.value.details['paths'] == [['model_id']]


@pytest.mark.parametrize('kind', ['external_false', 'external_integer', 'validation_false', 'ood_policy',
    'heads', 'normalization_width', 'scale_zero', 'nonfinite', 'bounds', 'target_missing',
    'scenario_missing', 'engine_duplicate', 'attention_width', 'feature_version', 'stage_order', 'checkpoint_split', 'schema'])
def test_inconsistent_contract_is_rejected(kind):
    contract = complete_contract()
    if kind == 'external_false': contract['hard_constraints_external'] = False
    elif kind == 'external_integer': contract['hard_constraints_external'] = 1
    elif kind == 'validation_false': contract['final_validation_required'] = False
    elif kind == 'ood_policy': contract['ood_policy'] = 'ignore'
    elif kind == 'heads': contract['output_heads'] = ['policy', 'invented']
    elif kind == 'normalization_width': contract['normalization']['node']['mean'].pop()
    elif kind == 'scale_zero': contract['normalization']['state']['scale'][0] = 0.
    elif kind == 'nonfinite': contract['architecture_parameters']['dropout'] = float('nan')
    elif kind == 'bounds': contract['normalization']['edge']['minimum'][0] = 2.
    elif kind == 'target_missing': contract['target_normalization'] = {}
    elif kind == 'scenario_missing': contract['supported_scenarios'].append('another')
    elif kind == 'engine_duplicate': contract['simulator_requirements']['engines'] *= 2
    elif kind == 'attention_width': contract['architecture_parameters']['attention_heads'] = 3
    elif kind == 'feature_version': contract['domain_versions']['feature_schema'] = 'older'
    elif kind == 'stage_order': contract['trained_stages'] = ['simulator_value_training']
    elif kind == 'checkpoint_split': contract['checkpoint_selection']['split'] = 'test'
    else: contract['input_schema'] = 'unknown'
    with pytest.raises(PlannerError, match='MODEL_(CONTRACT_INVALID|SCHEMA_UNSUPPORTED)'):
        validate_model_contract(contract)


def test_registration_preserves_training_record_dataset_and_experimental_state(registry_fixture):
    from planner.domain import ModelRegistryEntry
    from planner.plugins.training.core.storage import by_role, read_json
    planner, make_run = registry_fixture
    run = make_run(); original = run.to_dict()
    entry = register_with_literal_benchmark(planner, run)
    assert run.to_dict() == original
    assert entry.state == 'EXPERIMENTAL'
    assert read_json(planner, by_role(entry, 'model-training-record')) == original
    assert read_json(planner, by_role(entry, 'dataset-manifest')) == run.dataset_manifest
    assert entry.provenance['training_run_id'] == entry.contract['training_run_id']
    assert {'register_model', 'promote_model'} <= planner.get_catalogue()['operations'].keys()
    planner.artifact_store.save(planner.project.name, planner.project)
    restored = planner.artifact_store.open(planner.project.name).get_item(entry.name)
    assert isinstance(restored, ModelRegistryEntry) and restored.to_dict() == entry.to_dict()


@pytest.mark.parametrize('case,code', [('incomplete', '0719_MODEL_TRAINING_INCOMPLETE'), ('contract', '0698_MODEL_CONTRACT_INVALID'),
    ('dataset', '0246_DATASET_MANIFEST_MISMATCH'), ('config', '0720_MODEL_TRAINING_MISMATCH'), ('weights', '0722_MODEL_WEIGHTS_MISMATCH')])
def test_invalid_registration_does_not_publish_entry(registry_fixture, case, code):
    from planner.plugins.training.core.storage import by_role
    planner, make_run = registry_fixture
    run = make_run(lambda value: value.pop('normalization')) if case == 'contract' else make_run()
    if case == 'incomplete': run.state = 'FAILED'
    elif case == 'dataset': run.dataset_manifest['dataset_id'] = '0'*64
    elif case == 'config': run.config['seed'] += 1
    elif case == 'weights':
        reference = by_role(run, 'model-weights')
        (planner.artifact_store.project_path(planner.project.name)/reference.relative_path).write_bytes(b'x'*reference.size_bytes)
    before = planner.project.to_dict()
    with pytest.raises(Exception, match=code):
        planner.register_model(run)
    assert planner.project.to_dict() == before


def test_simulator_requirements_come_only_from_selected_train_profiles(tmp_path):
    from planner.domain import DatasetManifest
    from planner.plugins.training.core.storage import publish_json, publish_records
    from planner.plugins.training.graph_transformer.model.contracts import (
        dataset_simulator_requirements,
    )
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    calls = []
    def engine(kind, name):
        calls.append((kind, name))
        assert kind == 'twin' and name == 'laboratory_twin'
        return NS(spec=NS(plugin_id=name, plugin_version='1.0.0', implementation_digest='b'*64, scenarios=['laboratory']))
    planner = NS(artifact_store=store, project=store.create('profiles'), run_directory=tmp_path/'run', registry=NS(get=engine))
    reference = publish_json(planner, 'training-instance', {'intent': {'scenario': {
        'scenario': 'laboratory', 'profile': {'twin': 'laboratory_twin'}}}})
    index, _ = publish_records(planner, 'instances-index', [{'split': 'train', 'reference': reference.to_dict()},
                                                           {'split': 'test', 'reference': {'must_not_be_read': True}}])
    result = dataset_simulator_requirements(planner, DatasetManifest(name='fixture', artifacts=[index]))
    assert result == complete_contract()['simulator_requirements']
    assert calls == [('twin', 'laboratory_twin')]


def test_promotion_is_explicit_immutable_and_requires_saved_evidence(registry_fixture, monkeypatch):
    """Проверяется механизм допуска; fixture gates не подтверждают качество модели."""
    from planner.plugins.training.graph_transformer.evaluation import approval
    planner, make_run = registry_fixture
    entry = register_with_literal_benchmark(planner, make_run())
    original = entry.to_dict()
    with pytest.raises(Exception, match='MODEL_PROMOTION_INVALID'):
        planner.promote_model(entry, state='PRODUCTION')
    with pytest.raises(Exception, match='BENCHMARK_REQUIRED'):
        planner.promote_model(entry, state='VALIDATED')
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'fixture': True})
    from tests.fixtures.benchmark import admission_evidence, save_benchmark
    evidence = admission_evidence(model_hash=entry.contract['weights_sha256'],
        dataset_hash=entry.contract['training_dataset_id'], versions={'fixture': True})
    benchmark = save_benchmark(planner, evidence)
    planner.project.add_item(benchmark)
    validated = planner.promote_model(entry, state='VALIDATED', benchmark=benchmark.name)
    production = planner.promote_model(validated, state='PRODUCTION', benchmark=benchmark.name)
    retired = planner.promote_model(production, state='RETIRED')
    rejected = planner.promote_model(entry, state='REJECTED')
    assert entry.to_dict() == original and entry.state == 'EXPERIMENTAL'
    assert [validated.state, production.state, retired.state, rejected.state] == ['VALIDATED', 'PRODUCTION', 'RETIRED', 'REJECTED']
    assert set(production.benchmark['roles']) == {'l2'}
    for terminal in (retired, rejected):
        with pytest.raises(Exception, match='OPERATION_PARAMETERS_INVALID'):
            planner.promote_model(terminal, state='EXPERIMENTAL')
    planner.project.get_item(benchmark.name).metrics['gates']['cost_improvement'] = False
    with pytest.raises(Exception, match='BENCHMARK_EVIDENCE_MISMATCH'):
        planner.promote_model(entry, state='VALIDATED', benchmark=benchmark.name)


@pytest.mark.parametrize('modes', [[], ['teacher_assist'] * 3, ['teacher_assist', 'neural_guided_search', 'unknown_mode']])
def test_model_modes_must_cover_exactly_the_three_declared_protocols(modes):
    contract = complete_contract()
    contract['inference_modes'] = modes
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        validate_model_contract(contract)
