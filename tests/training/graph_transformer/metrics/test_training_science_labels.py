"""Training §20: готовые наблюдения/результаты, без научных прогонов и обучения."""

from copy import deepcopy

import pytest

from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.label_sources import declare
from mission_planner.plugins.training.core.storage import read_json
from mission_planner.plugins.training.graph_transformer.data import rollouts as evaluation
from mission_planner.plugins.training.graph_transformer.data.episodes import episode_record as build_episode
from mission_planner.plugins.training.graph_transformer.metrics.science_labels import metadata, summarize
from mission_planner.storage.payloads import hydrate
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.data.test_training_episode_contract import ready_episode
from training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation, rows
from training.graph_transformer.data.test_training_instance_contract import input_factory


def literal(dataset, *, kind='validated_science_outcome'):
    return declare(ScienceEvaluation(name='literal', fidelity='literal_fixture', metrics={'score': 2., 'sigma': .3},
        metric_units={'score': '1', 'sigma': 'rad'}, inference={'fisher': [[1.]], 'image': [[2.]], 'fit': 'literal'}),
        dataset, producer='laboratory.literal', kind=kind, overrides={'sigma': 'fast_estimate'},
        information=('fisher',), information_kind='fast_estimate', quality=('fit',), quality_metrics=('score',))


def test_public_stage_keeps_science_summary_and_payloads_after_project_transfer(ready_evaluation, tmp_path):
    data = ready_evaluation
    data.success = False  # L3 может завершиться с ошибкой после одного успешного действия.
    simulated = data.planner.simulate_training(data.selected)
    evaluated = data.planner.run_science_generator(simulated)
    row = rows(data, evaluated)[0]
    label = read_json(data.planner, row['evaluation_ref'])
    summary = label['science_summary']
    assert summary['schedule_id'] == label['provenance']['plan_hash']
    assert summary['science_metrics'] == {'count': 1} and summary['fast_estimate'] == {}
    assert summary['synthetic_observation_summary']['record_count'] == 1
    assert summary['fisher_or_information_metrics'] == summary['inference_quality'] == {}
    dataset_ref = summary['artifacts']['synthetic_dataset']
    saved = SyntheticDataset.from_dict(read_json(data.planner, dataset_ref))
    assert saved.records == [] and saved.payload_refs['records']['sha256']
    assert hydrate(saved, data.planner.artifact_store, data.planner.project.name).records == [{'count': 1}]
    assert read_json(data.planner, row['l3_evaluation_ref'])['science'] is None
    before = list(data.calls)
    assert rows(data, data.planner.run_science_generator(evaluated)) == rows(data, evaluated)
    assert data.calls == before
    # Все ссылки сводки принадлежат CAS проекта, перенос включает и nested payloads.
    from mission_planner.app.manipulator import MissionPlanner
    store = data.planner.artifact_store
    store.save(data.planner.project.name, data.planner.project)
    bundle = store.export_bundle(data.planner.project.name, tmp_path/'science.tar.gz')
    restored = store.import_bundle('transferred', bundle)
    transferred = MissionPlanner(restored, registry=data.planner.registry, artifact_store=store, run_directory=tmp_path/'new-run')
    assert hydrate(SyntheticDataset.from_dict(read_json(transferred, dataset_ref)),
                   transferred.artifact_store, transferred.project.name).records == [{'count': 1}]


@pytest.mark.parametrize('ready_evaluation', [{'profile': {'observation': '', 'science': ''}}], indirect=True)
def test_absent_l4_preserves_null_science_and_disables_science_heads(ready_evaluation, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    data = ready_evaluation
    monkeypatch.setattr(episodes, 'episode_record', build_episode)
    simulated = data.planner.simulate_training(data.selected)
    evaluated = data.planner.run_science_generator(simulated)
    assert rows(data, evaluated) == rows(data, simulated)
    assert data.calls == [('twin', 42), ('twin', 43)]
    dataset = data.planner.build_dataset(evaluated, max_pairs_per_instance=0)
    assert all(entry['source']['stage'] != 'L4' for entry in dataset.manifest['head_label_sources'].values())
    for row in rows(data, evaluated):
        assert read_json(data.planner, row['evaluation_ref'])['science'] is None
        assert build_episode(data.planner, row)['expensive_labels']['l4_science'] is None


@pytest.mark.parametrize('ready_evaluation', [
    {'profile': {'observation': ''}}, {'profile': {'science': ''}}], indirect=True)
def test_incomplete_or_unknown_l4_is_configuration_error(ready_evaluation):
    data = ready_evaluation
    result = data.planner.run_science_generator(data.planner.simulate_training(data.selected), raise_on_error=False)
    assert not result['status']
    assert data.calls == [('twin', 42), ('twin', 43)]
    assert not list((data.planner.run_directory/'science-checkpoints').glob('*.json'))


def test_missing_configured_l4_engine_is_not_treated_as_absent(ready_evaluation, monkeypatch):
    data = ready_evaluation
    simulated = data.planner.simulate_training(data.selected)
    original = evaluation._registry

    def registry(planner):
        result = original(planner)
        del result.engines['science', 'fixture-science']
        return result

    monkeypatch.setattr(evaluation, '_registry', registry)
    response = data.planner.run_science_generator(simulated, raise_on_error=False)
    assert not response['status'] and 'ENGINE_UNAVAILABLE' in response['error']
    assert data.calls == [('twin', 42), ('twin', 43)]


@pytest.mark.parametrize('damage', ['dataset_type', 'dataset_plan', 'dataset_scenario', 'science_type',
                                    'science_plan', 'science_changes_input', 'no_sources', 'missing_metric', 'unit',
                                    'unit_unknown', 'unit_missing', 'nonfinite', 'kind', 'path'])
def test_wrong_l4_result_cannot_become_negative_training_label(ready_evaluation, monkeypatch, damage):
    data = ready_evaluation
    simulated = data.planner.simulate_training(data.selected)
    original = evaluation.invoke

    def invoke(engine, passport, method, *args, **kwargs):
        result = original(engine, passport, method, *args, **kwargs)
        if method == 'generate':
            if damage == 'dataset_type': return {}
            if damage == 'dataset_plan': result.schedule_hash = 'other'
            if damage == 'dataset_scenario': result.scenario.config['changed'] = True
        if method == 'infer':
            if damage == 'science_type': return {}
            if damage == 'science_plan': result.provenance['schedule_hash'] = 'other'
            if damage == 'science_changes_input':
                args[0].schedule_hash = result.provenance['schedule_hash'] = 'other'
            labels = result.provenance['training_labels']
            if damage == 'no_sources': del result.provenance['training_labels']
            if damage == 'missing_metric': labels['metrics'].clear()
            if damage == 'unit': labels['metrics']['count']['unit'] = 's'
            if damage in ('unit_unknown', 'unit_missing'):
                unit = 'not_a_physical_unit' if damage == 'unit_unknown' else None
                labels['metrics']['count']['unit'] = result.metric_units['count'] = unit
            if damage == 'nonfinite': result.metrics['count'] = float('nan')
            if damage == 'kind': labels['metrics']['count']['label_kind'] = 'costly_therefore_true'
            if damage == 'path': labels['information']['missing'] = {'path': ['inference', 'missing'], 'label_kind': 'fast_estimate'}
        return result

    monkeypatch.setattr(evaluation, 'invoke', invoke)
    response = data.planner.run_science_generator(simulated, raise_on_error=False)
    assert not response['status']
    assert any(code in response['error'] for code in ('TRAINING_SCIENCE_INVALID', 'LABEL_SOURCE_'))
    assert not list((data.planner.run_directory/'science-checkpoints').glob('*.json'))
    if damage.startswith('dataset_'):
        assert not any(call[0] == 'science' for call in data.calls)


def test_summary_references_large_fields_and_does_not_alias_input(input_factory):
    planner, make = input_factory
    intent, _ = make()
    data = SyntheticDataset(name='literal', scenario=intent.scenario, schedule_hash='plan', records=[{'observation': 'done'}])
    science = literal(data)
    before = science.to_dict()
    saved, summary = summarize(planner, data, science)
    assert science.to_dict() == before
    assert saved['inference'] == {} and saved['payload_refs']['inference']['sha256']
    assert summary['science_metrics'] == {'score': 2.} and summary['fast_estimate'] == {'sigma': .3}
    field = summary['fisher_or_information_metrics']['fisher']
    assert field['path'] == ['inference', 'fisher'] and field['label_kind'] == 'fast_estimate'
    assert field['reference'] == summary['artifacts']['science_evaluation']
    restored = hydrate(ScienceEvaluation.from_dict(read_json(planner, field['reference'])), planner.artifact_store, planner.project.name)
    assert restored.inference == before['inference']


@pytest.mark.parametrize('engine_name', ['antenna', 'single_dish', 'svlbi'])
def test_builtin_classifications_are_explicit_without_executing_science(input_factory, monkeypatch, engine_name):
    from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
    from mission_planner.plugins.science.svlbi import VisibilityScienceEngine
    _, make = input_factory
    intent, _ = make()
    data = SyntheticDataset(name='literal', scenario=intent.scenario, schedule_hash='plan')
    engine = {'antenna': FisherScienceEngine, 'single_dish': SingleDishScienceEngine, 'svlbi': VisibilityScienceEngine}[engine_name]()
    result = ScienceEvaluation(name='literal', fidelity='declared_model', metric_units={'observations': '1', 'fisher_rank': '1', 'image_ssim': '1'},
        metrics={'observations': 2, 'fisher_rank': 1, 'image_ssim': .8}, inference={'estimate': [.5], 'fisher_image': [[1.]]})
    if engine_name == 'single_dish':
        # The label wrapper also attaches the declared program denominator.
        data.arrays['goals'] = []
        result.metrics['observation_completion'] = {}
        result.metric_units['observation_completion'] = '1'
    monkeypatch.setattr(engine, '_infer', lambda *args, **kwargs: result)
    checked = engine.infer(data)
    sources = metadata(checked, data)
    assert sources['observations']['label_kind'] == ('fast_estimate' if engine_name == 'single_dish' else 'validated_science_outcome')
    assert sources['fisher_rank']['label_kind'] == ('fast_estimate' if engine_name == 'single_dish' else 'validated_science_outcome')
    if engine_name == 'svlbi': assert sources['image_ssim']['label_kind'] == 'validated_science_outcome'
    if engine_name == 'antenna': assert checked.provenance['training_labels']['quality']['estimate']['label_kind'] == 'validated_science_outcome'


def test_composite_mission_preserves_child_fidelity_and_exact_paths(input_factory, monkeypatch):
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionScienceEngine
    from mission_planner.plugins.science.svlbi import VisibilityScienceEngine
    planner, make = input_factory
    intent, _ = make()
    child = SyntheticDataset(name='child', scenario=intent.scenario, schedule_hash='child-plan', arrays={'goals': []})
    child.scenario.profile.science = 'single_dish_completion'
    visibility = child.clone()
    visibility.scenario.profile.science = 'image'
    data = SyntheticDataset(name='parent', scenario=intent.scenario, schedule_hash='parent-plan',
        arrays={'single_dish': child.to_dict(), 'svlbi_sessions': {'session.with.dots': visibility.to_dict()}})
    monkeypatch.setattr(SingleDishScienceEngine, '_infer', lambda *args: ScienceEvaluation(
        name='completion', fidelity='proxy', metrics={'completion': .5, 'observation_completion': {}},
        metric_units={'completion': '1', 'observation_completion': '1'}))
    monkeypatch.setattr(VisibilityScienceEngine, '_infer', lambda *args: ScienceEvaluation(
        name='image', fidelity='visibility_and_image', metrics={'image_ssim': .8}, metric_units={'image_ssim': '1'},
        inference={'fisher_image': [[1.]], 'solver_message': 'literal'}))
    evaluated = MissionScienceEngine().infer(data)
    sources = metadata(evaluated, data)
    assert sources['completion']['fidelity'] == 'proxy' and sources['completion']['label_kind'] == 'fast_estimate'
    assert sources['svlbi:session.with.dots:image_ssim']['fidelity'] == 'visibility_and_image'
    _, summary = summarize(planner, data, evaluated)
    assert summary['science_metrics'] == {'svlbi:session.with.dots:image_ssim': .8}
    # The visibility stub declares no program denominator: the composite must
    # not promote the empty Single Dish denominator to the whole mission.
    assert summary['fast_estimate'] == {'completion': .5, 'observation_completion': {}}
    entry = summary['fisher_or_information_metrics']['svlbi:session.with.dots:fisher_image']
    assert entry['path'] == ['inference', 'svlbi_sessions', 'session.with.dots', 'inference', 'fisher_image']
    science = hydrate(ScienceEvaluation.from_dict(read_json(planner, entry['reference'])), planner.artifact_store, planner.project.name)
    from mission_planner.plugins.twin.label_sources import field_value
    assert field_value(science.to_dict(), entry['path']) == [[1.]]


@pytest.mark.parametrize('ready_evaluation', [{'config': {'objectives': [
    {'name': 'count', 'source': 'science', 'metric': 'count', 'unit': '1', 'direction': 'max'}]}}], indirect=True)
def test_science_origin_survives_public_dataset_and_model_contract(ready_evaluation, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_manifest
    from mission_planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    from mission_planner.storage.local_project_store import digest
    from training.graph_transformer.model.test_model_contract import contract_inputs
    data = ready_evaluation
    monkeypatch.setattr(episodes, 'episode_record', build_episode)
    evaluated = data.planner.run_science_generator(data.planner.simulate_training(data.selected))
    manifest = data.planner.build_dataset(evaluated, max_pairs_per_instance=0).manifest
    head = 'objective:count'
    source = manifest['head_label_sources'][head]['source']
    assert source['origin']['producer'] == 'laboratory.ready_science'
    assert source['label_kind'] == 'validated_science_outcome' and source['fidelity'] == 'fixture'
    _, _, args = contract_inputs()
    args.update(heads=[head], head_usage={head: 2},
        stages=[{'name': name, 'epochs': 1} for name in ('gds_imitation_pretrain', 'simulator_value_training')],
        selected={'stage': 'simulator_value_training', 'epoch': 2})
    assert build_model_contract(manifest, **args)['head_label_sources'][head]['label_source'] == source
    bad = deepcopy(manifest)
    del bad['head_label_sources'][head]['source']['label_kind']
    bad['dataset_id'] = digest({key: value for key, value in bad.items() if key != 'dataset_id'})
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        validate_dataset_manifest(bad)


def test_source_value_units_and_label_kind_are_preserved_and_cannot_be_forged(ready_episode):
    from mission_planner.domain.plans import schedule_hash
    from mission_planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
        add_sources,
        merge_sources,
    )
    data = ready_episode
    data.plan.scenario.config['objectives'] = [{'name': 'measured', 'source': 'science', 'metric': 'measured', 'unit': 's', 'direction': 'min'}]
    labels = deepcopy(data.labels)
    labels.update(simulation_success=True, science={'fidelity': 'fixture', 'metrics': {'measured': 2000.},
        'provenance': {'training_labels': {'metrics': {'measured': {'producer': 'laboratory.literal',
            'quantity': 'duration', 'unit': 'ms', 'fidelity': 'fixture', 'label_kind': 'fast_estimate'}}}}}, objectives={'measured': 2.})
    labels['provenance']['plan_hash'] = schedule_hash(data.plan)
    episode, _ = data.make(labels)
    descriptor = episode['label_sources']['objective:measured']
    assert descriptor['origin']['unit'] == 'ms' and descriptor['unit'] == 's'
    assert descriptor['label_kind'] == 'fast_estimate' and descriptor['tier'] == 'expensive'
    forged = deepcopy(episode)
    forged['metrics']['objective:measured'] = 999.
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        validate_episode(forged)
    first = {}; add_sources(first, episode)
    labels['science']['provenance']['training_labels']['metrics']['measured']['label_kind'] = 'validated_science_outcome'
    other, _ = data.make(labels)
    second = {}; add_sources(second, other)
    with pytest.raises(PlannerError, match='LABEL_SOURCE_CONFLICT'):
        merge_sources(first, second)
