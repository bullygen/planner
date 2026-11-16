"""Индивидуальные nested L3/L4 паспорта: только малый вымышленный прибор."""

import pytest
from application.test_recovery import LabScheduler
from application.test_recovery import laboratory as recovery_laboratory
from application.test_science_degradation import LaboratoryTwin, configuration
from application.test_science_degradation import fixture as laboratory

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.fidelity import assess_fidelity
from mission_planner.domain import ScheduleCandidate, TwinRunResult
from mission_planner.domain.plans import schedule_hash
from mission_planner.plugins.training.core.storage import iter_records, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.data.rollouts import BatchControl
from mission_planner.plugins.training.graph_transformer.metrics.rollout_records import (
    RolloutRecorder,
    reusable_rollouts,
)
from mission_planner.plugins.twin.uncertainty import assess_ensemble
from mission_planner.storage.payloads import hydrate
from training.graph_transformer.data.test_dataset_manifest import FixtureTrainingDomain, manifest_factory


def recorder_for(planner, registry, plan):
    planner.registry = registry
    registry.plugins = (ApplicationPlugin(name='lab', training_domains={plan.scenario.scenario: FixtureTrainingDomain()}),)
    source_ref = publish_json(planner, 'original-input', {'scenario': plan.scenario.to_dict()}).to_dict()
    plan_ref = publish_json(planner, 'original-plan', plan.to_dict()).to_dict()
    return RolloutRecorder(planner, {'instance_hash': source_ref['sha256'], 'instance_ref': source_ref,
        'plan_hash': schedule_hash(plan), 'plan_ref': plan_ref, 'seed': plan.scenario.seed}, BatchControl(planner), split='train')


def saved_records(planner, recorder):
    return [read_json(planner, row['reference']) for row in iter_records(planner, recorder.reference)]


def test_each_sample_and_reference_has_exact_inputs_seeds_and_output_refs(manifest_factory):
    planner, _ = manifest_factory
    plan, registry = laboratory()
    config = configuration()
    config['fault_strata'][1] = {'name': 'offset', 'probability': .25, 'changes': [{'path': ['offset_s'], 'value': 2.}]}
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        report = assess_ensemble(plan, registry, config, rollout_recorder=recorder)
    records = saved_records(planner, recorder)
    assert recorder.count == recorder.twin_calls == report['twin_calls'] == len(records) == 3
    assert [v['context']['phase'] for v in records] == ['sample', 'sample', 'reference']
    assert records[1]['provenance']['seed'] == records[2]['provenance']['seed']
    assert records[1]['provenance']['sampled_parameters'] == config['fault_strata'][1]['changes']
    assert records[2]['provenance']['sampled_parameters'] == []
    assert len({v['rollout_id'] for v in records}) == 3
    for item in records:
        provenance = item['provenance']
        assert item['status'] == 'complete' and item['simulation_success'] is True
        assert provenance['instance_hash'] == recorder.source['instance_hash']
        actual_plan = ScheduleCandidate.from_dict(read_json(planner, provenance['plan_ref']))
        assert schedule_hash(actual_plan) == provenance['plan_hash']
        execution = hydrate(TwinRunResult.from_dict(read_json(planner, item['outputs']['twin'])), planner.artifact_store, planner.project.name)
        assert schedule_hash(execution.schedule) == provenance['plan_hash']
        assert set(item['outputs']) == set(provenance['runtime_engines']) == {'twin', 'observation', 'science'}
        assert item['inputs']['observation'] == item['outputs']['twin']
        assert item['inputs']['science'] == item['outputs']['observation']
        assert all(v['call_status'] == 'returned' for v in provenance['runtime_engines'].values())
        assert read_json(planner, item['outputs']['observation'])['payload_refs']['arrays']['sha256']
        summary = item['science_summary']
        assert summary['schedule_id'] == provenance['plan_hash']
        assert summary['science_metrics'] == {} and 'duration' in summary['fast_estimate']
        assert summary['artifacts'] == {'synthetic_dataset': item['outputs']['observation'],
                                        'science_evaluation': item['outputs']['science']}
    samples = report['samples']
    assert samples[0]['rollout_ref'] == samples[0]['reference_rollout_ref']
    assert samples[1]['rollout_ref'] != samples[1]['reference_rollout_ref']
    assert read_json(planner, samples[1]['reference_rollout_ref']) == records[2]
    assert reusable_rollouts(planner, registry, recorder.reference)
    assert not list(planner.run_directory.glob('assessment-rollouts-*.jsonl'))


@pytest.mark.parametrize('stage', ['science', 'physical'])
def test_invalid_nested_labels_are_not_counted_as_hardware_failure(manifest_factory, monkeypatch, stage):
    from application.test_science_degradation import LaboratoryScience

    from mission_planner.errors import PlannerError
    planner, _ = manifest_factory
    plan, registry = laboratory()
    recorder = recorder_for(planner, registry, plan)
    original = LaboratoryScience.infer

    def invalid(self, dataset):
        result = original(self, dataset)
        del result.provenance['training_labels']
        return result

    if stage == 'science':
        monkeypatch.setattr(LaboratoryScience, 'infer', invalid)
    else:
        twin = LaboratoryTwin.simulate_nominal

        def invalid_physical(self, *args, **kwargs):
            result = twin(self, *args, **kwargs)
            result.final_state = {'undeclared_value': 1.}
            return result

        monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', invalid_physical)
    with pytest.raises(PlannerError, match='ROLLOUT_CONTRACT_INVALID'), recorder:
        assess_ensemble(plan, registry, configuration(), rollout_recorder=recorder)
    saved = saved_records(planner, recorder)
    assert len(saved) == 1 and saved[0]['status'] == 'error'
    assert saved[0]['simulation_success'] is True and saved[0]['science_summary'] is None


def test_adaptive_fidelity_records_f1_and_reuses_sample_receipts(manifest_factory):
    planner, _ = manifest_factory
    plan, registry = laboratory()
    registry.register(LabScheduler())
    # F1 checker возвращает уже готовый структурный план, без dynamics/GDS.
    registry.resolve('scheduler', plan.scenario).check = lambda plan, **kwargs: plan
    config = configuration(); del config['samples_per_stratum']
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        report = assess_fidelity(plan, registry, config, {'stages': [
            {'tier': 'F2', 'samples_per_stratum': 1}, {'tier': 'F3', 'samples_per_stratum': 2}]}, rollout_recorder=recorder)
    records = saved_records(planner, recorder)
    assert len(records) == recorder.twin_calls == report['twin_calls'] == 7
    f1 = read_json(planner, report['nominal_rollout_ref'])
    assert f1['context']['phase'] == 'fidelity_nominal' and set(f1['outputs']) == {'twin'}
    assert [entry['new_runs'] for entry in report['fidelity_history']] == [2, 2]
    assert len({entry['rollout_ref']['sha256'] for entry in report['samples']}) == 4


def test_recovery_records_original_and_each_repaired_plan(manifest_factory):
    from mission_planner.plugins.twin.recovery import assess_recovery
    planner, _ = manifest_factory
    plan, registry, config = recovery_laboratory()
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        report = assess_recovery(plan, registry, config, rollout_recorder=recorder)
    records = saved_records(planner, recorder)
    assert len(records) == 3 and recorder.twin_calls == 3
    assert read_json(planner, report['nominal_rollout_ref'])['context']['phase'] == 'recovery_nominal'
    for row, case in zip(report['samples'], config['cases']):
        saved = read_json(planner, row['rollout_ref'])
        assert saved['context']['case'] == case
        assert saved['provenance']['plan_hash'] == row['candidate_schedule_hash']


@pytest.mark.parametrize('failure', ['raise', 'negative'])
def test_failed_sample_is_preserved_and_reference_remains_independent(manifest_factory, monkeypatch, failure):
    planner, _ = manifest_factory
    plan, registry = laboratory()
    original = LaboratoryTwin.simulate_nominal
    def simulate(self, schedule, seed=42):
        result = original(self, schedule, seed)
        if failure == 'negative' and schedule.scenario.config['offset_s'] == 2.:
            result.success = False
        return result
    monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', simulate)
    config = configuration()
    if failure == 'raise':
        config['fault_strata'][1] = {'name': 'broken', 'probability': .25, 'changes': [{'path': ['offset_s'], 'value': 99.}]}
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        report = assess_ensemble(plan, registry, config, rollout_recorder=recorder)
    records = saved_records(planner, recorder)
    broken = read_json(planner, report['samples'][1]['rollout_ref'])
    assert len(records) == 3
    assert broken['status'] == ('error' if failure == 'raise' else 'simulation_failure')
    assert broken['simulation_success'] is (None if failure == 'raise' else False)
    assert broken['provenance']['runtime_engines']['twin']['call_status'] == ('raised' if failure == 'raise' else 'returned')
    assert bool(broken['outputs']) is (failure == 'negative')
    assert read_json(planner, report['samples'][1]['reference_rollout_ref'])['status'] == 'complete'


def test_external_input_of_only_fault_variant_invalidates_saved_index(manifest_factory, monkeypatch, tmp_path):
    from mission_planner.app.provenance import content_hash
    planner, _ = manifest_factory
    plan, registry = laboratory()
    asset = tmp_path / 'fault-only.txt'; asset.write_text('version one')
    def inputs(self, scenario):
        return {'external_hash': content_hash(asset)} if scenario.config['offset_s'] == 2. else {}
    monkeypatch.setattr(LaboratoryTwin, 'scenario_provenance_inputs', inputs, raising=False)
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        assess_ensemble(plan, registry, configuration(), rollout_recorder=recorder)
    assert reusable_rollouts(planner, registry, recorder.reference)
    asset.write_text('version two')
    assert not reusable_rollouts(planner, registry, recorder.reference)
    assert saved_records(planner, recorder)[1]['provenance']['runtime_engines']['twin']['passport']['scenario_inputs']['external_hash'] != content_hash(asset)


def test_cancelled_nested_run_keeps_receipt_and_propagates_cancellation(manifest_factory, monkeypatch):
    planner, _ = manifest_factory
    plan, registry = laboratory()
    def cancel(self, *args, **kwargs):
        raise RuntimeError('fixture cancellation')
    monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', cancel)
    recorder = recorder_for(planner, registry, plan)
    with pytest.raises(RuntimeError, match='fixture cancellation'), recorder:
        assess_ensemble(plan, registry, configuration(), rollout_recorder=recorder)
    saved = saved_records(planner, recorder)
    assert len(saved) == 1 and saved[0]['status'] == 'error'
    assert saved[0]['error']['message'] == 'fixture cancellation'
    assert not list(planner.run_directory.glob('assessment-rollouts-*.jsonl'))


def test_recording_releases_fault_payloads_before_reference(manifest_factory, monkeypatch):
    import weakref

    from application.test_science_degradation import LaboratoryObserver
    planner, _ = manifest_factory
    plan, registry = laboratory()
    config = configuration(); config['fault_strata'] = [config['fault_strata'][1] | {'probability': 1.}]
    simulate, generate, references = LaboratoryTwin.simulate_nominal, LaboratoryObserver.generate, []
    def observe(self, execution, **kwargs):
        result = generate(self, execution, **kwargs)
        if execution.schedule.scenario.config['offset_s']:
            references.extend([weakref.ref(execution), weakref.ref(result)])
        return result
    def run(self, schedule, **kwargs):
        if references and not schedule.scenario.config['offset_s']:
            assert all(ref() is None for ref in references)
        return simulate(self, schedule, **kwargs)
    monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', run)
    monkeypatch.setattr(LaboratoryObserver, 'generate', observe)
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        assess_ensemble(plan, registry, config, rollout_recorder=recorder)
    assert recorder.count == 2 and all(ref() is None for ref in references)


@pytest.fixture
def assessment_pipeline(manifest_factory, monkeypatch):
    from application.test_science_degradation import LaboratoryObserver, LaboratoryScience

    from mission_planner.domain import ExperimentIntent, TeacherPlans
    from mission_planner.plugins.training.core.storage import publish_records
    from mission_planner.plugins.training.graph_transformer.data import rollouts as evaluation
    from mission_planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    planner, _ = manifest_factory
    plan, registry = laboratory()
    plan.scenario.config['robustness'] = {'configuration': configuration()}
    registry.register(LabScheduler())
    calls = []
    original = LaboratoryTwin.simulate_nominal
    def simulate(self, schedule, seed=42):
        calls.append((schedule.scenario.config['offset_s'], seed))
        return original(self, schedule, seed)
    monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', simulate)
    def engines(registry, **context):
        for engine in (LabScheduler(), LaboratoryTwin(), LaboratoryObserver(), LaboratoryScience()):
            registry.register(engine)
    registry.plugins = (ApplicationPlugin(name='lab', register_engines=engines,
                                         training_domains={'laboratory': FixtureTrainingDomain()}),)
    planner.registry = registry
    monkeypatch.setattr(evaluation, 'software_manifest', lambda **kwargs: {'fixture': 'stable'})
    intent = ExperimentIntent(name='input', scenario=plan.scenario.clone(), goals=plan.goals.clone())
    instance = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
    source = publish_json(planner, 'training-instance', instance)
    index, _ = publish_records(planner, 'instances-index', [
        {'instance_id': 'input', 'family_id': 'family', 'split': 'train', 'reference': source.to_dict()}])
    record = {'plan_id': 'prepared', 'instance_id': 'input', 'family_id': 'family', 'split': 'train',
              'instance_ref': source.to_dict(), 'seed': 42, 'actions': [a.to_dict() for a in plan.actions]}
    reference = publish_json(planner, 'teacher-plan', record)
    plans, _ = publish_records(planner, 'plans-index', [{key: record[key] for key in ('plan_id', 'instance_id', 'family_id', 'split')} |
        {'reference': reference.to_dict(), 'simulate': True}])
    return planner, TeacherPlans(name='selected', instances_ref=index, artifacts=[plans]), calls


def test_msb_pipeline_reuses_nested_cache_and_transfers_all_receipts(assessment_pipeline, tmp_path):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.plugins.training.core.storage import by_role
    planner, selected, calls = assessment_pipeline
    simulated = planner.simulate_training(selected)
    evaluated = planner.run_science_generator(simulated)
    assert len(calls) == 4  # Один основной L3, два sample и один reference.
    row = next(iter(iter_records(planner, by_role(evaluated, 'plans-index'))))
    label = read_json(planner, row['evaluation_ref'])
    report = read_json(planner, label['robustness_ref'])
    assert report['twin_calls'] == report['recorded_rollout_count'] == 3
    assert report['rollouts_ref'] == label['robustness_rollouts_ref']
    assert planner.run_science_generator(simulated).to_dict() == evaluated.to_dict()
    assert len(calls) == 4
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    archive = store.export_bundle(planner.project.name, tmp_path / 'recorded.tar.gz')
    project = store.import_bundle('copied', archive)
    target = MissionPlanner(project, artifact_store=store, registry=planner.registry, run_directory=tmp_path/'copied-run')
    refs = list(iter_records(target, label['robustness_rollouts_ref']))
    assert len(refs) == 3
    for record in refs:
        saved = read_json(target, record['reference'])
        for reference in saved['outputs'].values():
            assert read_json(target, reference)['type']
    assert reusable_rollouts(target, target.registry, label['robustness_rollouts_ref'])


def test_msb_cache_invalidates_external_file_used_only_by_nested_variant(assessment_pipeline, monkeypatch, tmp_path):
    from mission_planner.app.provenance import content_hash
    from mission_planner.plugins.training.core.storage import by_role
    planner, selected, calls = assessment_pipeline
    asset = tmp_path/'fault-input'; asset.write_text('one')
    monkeypatch.setattr(LaboratoryTwin, 'scenario_provenance_inputs',
        lambda self, scene: {'asset': content_hash(asset)} if scene.config['offset_s'] == 2. else {}, raising=False)
    simulated = planner.simulate_training(selected)
    first = planner.run_science_generator(simulated)
    assert len(calls) == 4
    asset.write_text('two')
    second = planner.run_science_generator(simulated)
    assert len(calls) == 7  # Номинальный L3 не повторяется.
    a = next(iter(iter_records(planner, by_role(first, 'plans-index'))))
    b = next(iter(iter_records(planner, by_role(second, 'plans-index'))))
    assert a['evaluation_ref'] != b['evaluation_ref'] and a['execution_ref'] == b['execution_ref']


def test_antenna_recovery_wires_recorder_with_all_physics_replaced(manifest_factory, monkeypatch):
    from mission_planner.physics.antenna import antenna_network
    from mission_planner.plugins.twin.antenna import antenna_recovery as recovery
    planner, _ = manifest_factory
    plan, registry = laboratory()
    registry.register(LabScheduler())
    plan.scenario.scenario = 'antennaarray'
    plan.diagnostics['check_level'] = 'dynamics'
    plan.checked_hash = schedule_hash(plan)  # Готовая fixture, физический checker здесь заменён.
    for engine in registry.engines.values(): engine.spec.scenarios = ['antennaarray']
    monkeypatch.setattr(recovery, 'validate_configuration', lambda *args: None)
    monkeypatch.setattr(recovery, 'prepare_antenna_event', lambda plan, *args, **kwargs: (plan.clone(), {'at_s': 0., 'resume_s': 0.}))
    monkeypatch.setattr(recovery, 'repair_antenna_event', lambda plan, *args, **kwargs: plan.clone())
    monkeypatch.setattr(antenna_network, 'network_availability', lambda *args, **kwargs: {})
    monkeypatch.setattr(antenna_network, 'attach_network_availability', lambda result, scenario: result)
    monkeypatch.setattr(recovery, 'changed_goal_count', lambda *args: 0)
    monkeypatch.setattr(recovery, 'science_summary', lambda *args, **kwargs: {'quality_pass': True, 'applicability': []})
    monkeypatch.setattr(recovery, 'science_comparison', lambda *args: {})
    monkeypatch.setattr(recovery, 'summarize_cases', lambda *args: {})
    config = {'seed': 3, 'cases': [{'name': 'fixture', 'probability': 1., 'event': {}, 'window_s': [0., 10.]}]}
    recorder = recorder_for(planner, registry, plan)
    with recorder:
        result = recovery.assess_antenna_recovery(plan, registry, config, rollout_recorder=recorder)
    assert recorder.count == 2
    assert read_json(planner, result['nominal_rollout_ref'])['context']['phase'] == 'recovery_nominal'
    assert read_json(planner, result['samples'][0]['rollout_ref'])['context']['case'] == config['cases'][0]


@pytest.mark.parametrize('postprocess_error', [False, True])
def test_nested_soap_hook_retains_actual_native_input_without_raw_telemetry(manifest_factory, monkeypatch, tmp_path, postprocess_error):
    import json
    from contextlib import nullcontext
    from types import SimpleNamespace

    from mission_planner.plugins.training.graph_transformer.environment.adapters import (
        SpacecraftTrainingDomain,
    )
    from mission_planner.plugins.twin.rollouts import rollout_scope
    from mission_planner.storage.local_project_store import file_digest
    class LiteralNativeDomain(FixtureTrainingDomain):
        # Только I/O hook SOAP; физические входы лабораторной fixture не меняются.
        retain_rollout_outputs = SpacecraftTrainingDomain.retain_rollout_outputs
        retain_rollout_failure = SpacecraftTrainingDomain.retain_rollout_failure
    planner, _ = manifest_factory
    plan, registry = laboratory()
    recorder = recorder_for(planner, registry, plan)
    registry.plugins = (ApplicationPlugin(name='lab', training_domains={'laboratory': LiteralNativeDomain()}),)
    input_file = tmp_path/'input.json'; input_file.write_text('{"actions": ["fixture"]}')
    telemetry = tmp_path/'telemetry.txt'; telemetry.write_text('prepared row')
    metadata = tmp_path/'run-provenance.json'
    metadata.write_text(json.dumps({'inputs_unchanged': True, 'before': {'input_sha256': file_digest(input_file)}}))
    original = LaboratoryTwin.simulate_nominal
    def simulate(self, schedule, seed=42):
        value = original(self, schedule, seed)
        value.provenance = {'soap_result': {'run_id': 'literal-native', 'release': 'fixture', 'commit': 'b'*40,
            'artifacts': {'input': str(input_file), 'provenance': str(metadata), 'telemetry': str(telemetry)}}}
        if postprocess_error:
            from mission_planner.ports.simulator import SimulationResult, SimulationStatus
            native = value.provenance['soap_result']
            self.last_native_result = SimulationResult(ok=True, status=SimulationStatus.SUCCESS,
                run_id=native['run_id'], release=native['release'], commit=native['commit'], artifacts=native['artifacts'])
            raise ValueError('postprocess fixture error')
        return value
    monkeypatch.setattr(LaboratoryTwin, 'simulate_nominal', simulate)
    evidence = {}
    error = pytest.raises(ValueError, match='postprocess fixture error') if postprocess_error else nullcontext()
    with error, recorder, rollout_scope(recorder, plan, 42, {'phase': 'sample'}, evidence=evidence) as run:
        run.call(registry.resolve('twin', plan.scenario), 'simulate_nominal', plan, seed=42)
    value = read_json(planner, evidence['rollout_ref'])['provenance']
    assert value['soap_payload_hash'] == file_digest(input_file)
    assert value['soap']['commit'] == 'b'*40
    assert value['output_artifacts']['input']['reference']['sha256'] == file_digest(input_file)
    assert value['output_artifacts']['provenance']['reference']['sha256'] == file_digest(metadata)
    assert ('reference' in value['output_artifacts']['telemetry']) is postprocess_error


def test_mismatched_nested_seed_is_rejected_before_call(manifest_factory):
    from mission_planner.errors import PlannerError
    from mission_planner.plugins.twin.rollouts import rollout_scope
    planner, _ = manifest_factory
    plan, registry = laboratory()
    recorder = recorder_for(planner, registry, plan)
    with pytest.raises(PlannerError, match='ROLLOUT_CONTRACT_INVALID'), recorder:
        with rollout_scope(recorder, plan, 42, {}, evidence={}) as run:
            run.call(registry.resolve('twin', plan.scenario), 'simulate_nominal', plan, seed=43)
    assert not registry.resolve('twin', plan.scenario).calls
    assert recorder.twin_calls == 0 and saved_records(planner, recorder)[0]['status'] == 'error'


def test_science_input_records_intermediate_changes_as_separate_blob(manifest_factory):
    from mission_planner.plugins.twin.rollouts import rollout_scope
    planner, _ = manifest_factory
    plan, registry = laboratory()
    recorder = recorder_for(planner, registry, plan)
    evidence = {}
    with recorder, rollout_scope(recorder, plan, 42, {}, evidence=evidence) as run:
        execution = run.call(registry.resolve('twin', plan.scenario), 'simulate_nominal', plan, seed=42)
        data = run.call(registry.resolve('observation', plan.scenario), 'generate', execution, seed=42)
        data.arrays['duration'] = 123.
        run.call(registry.resolve('science', plan.scenario), 'infer', data)
    saved = read_json(planner, evidence['rollout_ref'])
    assert saved['inputs']['science'] != saved['outputs']['observation']
    assert read_json(planner, saved['outputs']['science'])['metrics']['duration'] == 123.
