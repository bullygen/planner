"""Training L3, CAS, L4: готовые отсчёты, без SOAP, реальной науки или обучения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from dataclasses import replace
from planner import MissionPlanner
from planner.domain.simulation import SimulatorResultEnvelope
from planner.domain import (
    DynamicConstraintFeedback,
    ScienceEvaluation,
    SyntheticDataset,
    TeacherPlans,
    TrainingInstances,
    TwinRunResult,
)
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
)
from planner.plugins.training.graph_transformer.data.batches import rollouts as evaluation
from planner.plugins.training.graph_transformer.data.episodes import episode_record
from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from planner.plugins.training.graph_transformer.data.batches.production import (
    select_simulation_batch,
    solve_teacher,
)
from tests.fixtures.dataset import FixtureTrainingDomain
from tests.planner.training.graph_transformer.environment.test_training_teacher_contract import ReadyTeacher


@pytest.fixture
def ready_evaluation(input_factory, monkeypatch, request):
    planner, make = input_factory
    intent, _ = make()
    intent.snapshot.profile.observation, intent.snapshot.profile.science = 'fixture-observation', 'fixture-science'
    options = getattr(request, 'param', {})
    for key, value in options.get('profile', {}).items():
        setattr(intent.snapshot.profile, key, value)
    intent.snapshot.config.update(options.get('config', {}))
    record = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
    data = NS(planner=planner, calls=[], creations=[], success=True, fail=None, cancel=False, version='first',
              engine_versions={kind: '1.0' for kind in ('twin', 'observation', 'science')},
              engine_inputs={kind: 'first' for kind in ('twin', 'observation', 'science')},
              context_inputs={kind: 'first' for kind in ('twin', 'observation', 'science')}, change_during=None)
    specs = {kind: planner.registry.get(kind, 'fixture-' + kind).spec for kind in ('twin', 'observation', 'science')}

    class ReadyTwin:
        def __init__(self):
            self.spec, self.cancelled = specs['twin'].clone(), None
            self.spec.plugin_version = data.engine_versions['twin']
            self.close_count = 0
            data.creations.append(self)

        def close(self):
            self.close_count += 1

        def provenance_inputs(self):
            return {'asset': data.engine_inputs['twin']}

        def model_inputs(self, snapshot):
            return {'input': data.context_inputs['twin'], 'domain': snapshot.domain}

        def simulate_nominal(self, schedule, seed):
            data.calls.append(('twin', seed))
            if data.change_during == 'twin': data.engine_inputs['twin'] = 'changed'
            if data.fail == 'twin': raise ValueError('fixture twin error')
            if data.fail == 'twin_type': return {'success': True}
            return TwinRunResult(name='execution', schedule=schedule.clone(), success=data.success,
                executed_actions=schedule.actions[:1] if not data.success else schedule.actions,
                feedback=DynamicConstraintFeedback(name='feedback', resource_profiles=[{'time_s': 0., 'sample': 2.}]),
                telemetry=[{'time_s': 0., 'temperature_k': 12.}, {'time_s': 1., 'temperature_k': 13.}],
                final_state={'temperature_k': 13.}, telemetry_units={'temperature_k': 'K'},
                provenance={'fixture_seed': seed, 'label_sources': {'schema_version': 'physical-label-sources-1.0',
                    'state': {'temperature_k': {'path': ['temperature_k'], 'unit': 'K', 'producer': 'laboratory.thermometer',
                        'quantity': 'temperature', 'fidelity': 'literal_fixture'}}, 'execution': {}, 'telemetry': {}}})

    class ReadyObserver:
        def __init__(self):
            self.spec = specs['observation'].clone()
            self.spec.plugin_version = data.engine_versions['observation']

        def provenance_inputs(self):
            return {'asset': data.engine_inputs['observation']}

        def model_inputs(self, snapshot):
            return {'input': data.context_inputs['observation'], 'domain': snapshot.domain}

        def generate(self, execution, seed):
            assert execution.telemetry[-1]['temperature_k'] == 13.
            assert execution.feedback.resource_profiles == [{'time_s': 0., 'sample': 2.}]
            assert not execution.payload_refs and not execution.feedback.payload_refs
            data.calls.append(('observation', seed, len(execution.executed_actions)))
            if data.change_during == 'observation': data.engine_inputs['observation'] = 'changed'
            if data.fail == 'observation': raise ValueError('fixture L4 error')
            data.cancel = data.fail == 'cancel'
            return SyntheticDataset(name='measurements', snapshot=execution.schedule.snapshot.clone(),
                schedule_hash=schedule_hash(execution.schedule), records=[{'count': len(execution.executed_actions)}])

    class ReadyScience:
        def __init__(self):
            self.spec = specs['science'].clone()
            self.spec.plugin_version = data.engine_versions['science']

        def provenance_inputs(self):
            return {'asset': data.engine_inputs['science']}

        def model_inputs(self, snapshot):
            return {'input': data.context_inputs['science'], 'domain': snapshot.domain}

        def infer(self, dataset):
            data.calls.append(('science',))
            if data.change_during == 'science': data.engine_inputs['science'] = 'changed'
            if data.fail == 'science': raise ValueError('fixture science error')
            from planner.plugins.science.label_sources import declare
            return declare(ScienceEvaluation(name='science', fidelity='fixture', metrics={'count': dataset.records[0]['count']},
                                     metric_units={'count': '1'}), dataset,
                           producer='laboratory.ready_science', kind='validated_science_outcome')

    def engines(registry, **kwargs):
        assert kwargs['artifact_store'] is planner.artifact_store
        for item in (ReadyTwin(), ReadyObserver(), ReadyScience()): registry.register(item)
    planner.registry.plugins = (replace(planner.registry.plugins[0], register_engines=engines,
        training_domains={'laboratory': FixtureTrainingDomain()}),)
    planner.registry.engines['scheduler', 'fixture-scheduler'] = ReadyTeacher(planner.registry.get('scheduler', 'fixture-scheduler').spec)
    monkeypatch.setattr(evaluation, 'software_manifest', lambda **kwargs: {'fixture_version': data.version})
    from planner.plugins.training.graph_transformer.data.batches import production as dataset
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': 'ready'})
    ref = publish_json(planner, 'training-instance', record)
    index, _ = publish_records(planner, 'instances-index', [{'instance_id': 'input', 'family_id': 'family',
        'split': 'train', 'reference': ref.to_dict()}])
    teachers = solve_teacher(planner, TrainingInstances(name='instances', artifacts=[index]), restarts=2)
    data.selected = select_simulation_batch(planner, teachers, max_rollouts=2, per_instance=2)
    return data


def rows(data, result):
    return list(iter_records(data.planner, by_role(result, 'plans-index')))


def replace_rows(data, result, changed):
    index, _ = publish_records(data.planner, 'plans-index', changed)
    return TeacherPlans(name='changed', instances_ref=result.instances_ref, artifacts=[index])


@pytest.mark.parametrize('workers', [1, 2])
def test_msb_stages_store_execution_once_and_l4_does_not_call_twin(ready_evaluation, workers):
    data = ready_evaluation
    planner = data.planner
    simulated = planner.simulate_training(data.selected, workers=workers)
    assert sorted(data.calls) == [('twin', 42), ('twin', 43)]
    source_rows = rows(data, simulated)
    for row in source_rows:
        saved = read_json(planner, row['execution_ref'])
        assert not saved['telemetry'] and saved['payload_refs']['telemetry']['sha256']
        assert not saved['feedback']['resource_profiles'] and saved['feedback']['payload_refs']['resource_profiles']
        label = read_json(planner, row['evaluation_ref'])
        assert label['science'] is None and label['objectives'] is None
        assert label['simulation_success'] is True and label['state_goal_ids'] == ['z', 'a']
    before = deepcopy(source_rows)
    evaluated = planner.run_science_generator(simulated, workers=workers)
    assert len([call for call in data.calls if call[0] == 'twin']) == 2
    assert len([call for call in data.calls if call[0] == 'science']) == 2
    for old, new in zip(source_rows, rows(data, evaluated)):
        assert old['execution_ref'] == new['execution_ref']
        assert old['evaluation_ref'] == new['l3_evaluation_ref'] != new['evaluation_ref']
        assert read_json(planner, old['evaluation_ref'])['science'] is None
        label = read_json(planner, new['evaluation_ref'])
        assert label['science']['metrics'] == {'count': 2}
        assert label['status'] == 'complete' and label['objectives'] == {}
        episode = episode_record(planner, new)
        assert episode['simulation_success'] is True and episode['science_evaluation']['fidelity'] == 'fixture'
    assert source_rows == before and len({id(twin) for twin in data.creations}) == 4
    calls = deepcopy(data.calls)
    assert planner.simulate_training(data.selected, workers=workers).to_dict() == simulated.to_dict()
    assert planner.run_science_generator(simulated, workers=workers).to_dict() == evaluated.to_dict()
    assert data.calls == calls
    assert all(twin.close_count == 1 for twin in data.creations)
    operations = [entry.get('operation') for entry in planner.journal.entries]
    assert 'simulate_training' in operations and 'run_science_generator' in operations


def test_l4_new_version_reuses_saved_l3_and_survives_project_transfer(ready_evaluation, tmp_path):
    data = ready_evaluation
    simulated = data.planner.simulate_training(data.selected)
    first = data.planner.run_science_generator(simulated)
    data.version = 'second-science'
    second = data.planner.run_science_generator(first)
    assert rows(data, first)[0]['evaluation_ref'] != rows(data, second)[0]['evaluation_ref']
    assert len([call for call in data.calls if call[0] == 'twin']) == 2
    store = data.planner.artifact_store
    store.save(data.planner.project.name, data.planner.project)
    archive = store.export_bundle(data.planner.project.name, tmp_path/'execution.tar.gz')
    restored = store.import_bundle('transferred', archive)
    target = MissionPlanner(restored, registry=data.planner.registry, artifact_store=store, run_directory=tmp_path/'new-run')
    transferred = target.run_science_generator(restored.get_item(simulated.name))
    assert len([call for call in data.calls if call[0] == 'twin']) == 2
    row = next(iter(iter_records(target, by_role(transferred, 'plans-index'))))
    assert read_json(target, row['evaluation_ref'])['science']['metrics'] == {'count': 2}


@pytest.mark.parametrize('damage', ['execution_ref', 'plan_hash', 'instance_hash', 'plan_record_hash', 'seed', 'success', 'telemetry'])
def test_invalid_saved_execution_is_rejected_before_l4(ready_evaluation, damage):
    data = ready_evaluation
    simulated = data.planner.simulate_training(data.selected)
    source = rows(data, simulated)
    row = source[0]
    if damage == 'execution_ref': row['execution_ref'] = source[1]['execution_ref']
    elif damage == 'telemetry':
        from planner.storage.local_project_store import safe_path
        saved = read_json(data.planner, row['execution_ref'])
        from planner.domain import ArtifactRef
        path = safe_path(data.planner.artifact_store.project_path(data.planner.project.name), ArtifactRef.from_dict(saved['payload_refs']['telemetry']).relative_path)
        path.write_text('broken')
    else:
        label = read_json(data.planner, row['evaluation_ref'])
        if damage == 'success': label['simulation_success'] = False
        else: label['provenance'][damage] = -1 if damage == 'seed' else 'bad'
        row['evaluation_ref'] = publish_json(data.planner, 'bad-label', label).to_dict()
    with pytest.raises(PlannerError, match='TRAINING_EXECUTION_INVALID|ARTIFACT_CORRUPTED'):
        evaluation.run_science_batch(data.planner, replace_rows(data, simulated, source[:1]), workers=1)
    assert not [call for call in data.calls if call[0] in ('observation', 'science')]


def test_failed_l3_retains_available_actions_for_science(ready_evaluation):
    data = ready_evaluation
    data.success = False
    simulated = evaluation.simulate_batch(data.planner, data.selected)
    result = evaluation.run_science_batch(data.planner, simulated)
    for row in rows(data, result):
        label = read_json(data.planner, row['evaluation_ref'])
        assert label['simulation_success'] is False and label['status'] == 'simulation_failure'
        assert label['science']['metrics'] == {'count': 1}


@pytest.mark.parametrize('field', ['plan_id', 'family_id', 'split'])
def test_index_identity_is_checked_before_l3_even_with_cached_result(ready_evaluation, field):
    data = ready_evaluation
    evaluation.simulate_batch(data.planner, data.selected)
    before = deepcopy(data.calls)
    changed = rows(data, data.selected)[:1]
    changed[0][field] = 'wrong'
    with pytest.raises(PlannerError, match='TRAINING_EXECUTION_INVALID'):
        evaluation.simulate_batch(data.planner, replace_rows(data, data.selected, changed))
    assert data.calls == before


def test_structural_rejection_does_not_call_l3_or_l4(ready_evaluation, monkeypatch):
    data = ready_evaluation
    original = FixtureTrainingDomain.check_plan
    def reject(self, planner, schedule):
        result = original(self, planner, schedule)
        result.status = 'INFEASIBLE'
        return result
    monkeypatch.setattr(FixtureTrainingDomain, 'check_plan', reject)
    simulated = evaluation.simulate_batch(data.planner, data.selected)
    result = evaluation.run_science_batch(data.planner, simulated)
    assert not data.calls
    assert all(read_json(data.planner, row['evaluation_ref'])['status'] == 'structural_rejection' for row in rows(data, result))


@pytest.mark.parametrize('failure', ['twin', 'twin_type', 'observation', 'science'])
def test_model_error_keeps_truthful_labels_and_available_l3(ready_evaluation, failure):
    data = ready_evaluation
    data.fail = failure
    simulated = evaluation.simulate_batch(data.planner, data.selected)
    result = evaluation.run_science_batch(data.planner, simulated)
    for row in rows(data, result):
        label = read_json(data.planner, row['evaluation_ref'])
        assert label['status'] == 'evaluation_error' and label['science'] is None and label['objectives'] is None
        assert label['error'][:4].isdigit() and label['error'][4] == '_'
        if failure != 'twin_type':
            assert 'fixture' in label['error'] and not label['error'].startswith('0000')
        assert label['simulation_success'] is (True if failure in ('observation', 'science') else None)
        assert bool(row['execution_ref']) is (failure in ('observation', 'science'))
        engines = label['provenance']['runtime_engines']
        assert engines['twin']['call_status'] == ('raised' if failure == 'twin' else 'returned')
        if failure in ('observation', 'science'):
            assert engines['observation']['call_status'] == ('raised' if failure == 'observation' else 'returned')
            assert engines['science']['call_status'] == ('not_called' if failure == 'observation' else 'raised')


def test_skipped_science_and_nonselected_rows_do_not_call_models(ready_evaluation):
    data = ready_evaluation
    output = evaluation.run_science_batch(data.planner, data.selected, enabled=False)
    assert rows(data, output) == rows(data, data.selected) and not data.calls
    source = rows(data, data.selected)
    for row in source: row['simulate'] = False
    skipped = replace_rows(data, data.selected, source)
    output = evaluation.run_science_batch(data.planner, evaluation.simulate_batch(data.planner, skipped))
    assert rows(data, output) == source and not data.calls


def test_l4_requires_l3_and_cancellation_is_not_cached(ready_evaluation):
    data = ready_evaluation
    with pytest.raises(PlannerError, match='TRAINING_EXECUTION_REQUIRED'):
        evaluation.run_science_batch(data.planner, data.selected)
    simulated = evaluation.simulate_batch(data.planner, data.selected)
    data.fail = 'cancel'
    def control():
        if data.cancel: raise RuntimeError('fixture cancelled')
    data.planner.control = control
    with pytest.raises(RuntimeError, match='fixture cancelled'):
        evaluation.run_science_batch(data.planner, simulated)
    assert not list((data.planner.run_directory/'science-checkpoints').glob('*.json'))
    assert not [call for call in data.calls if call[0] == 'science']


@pytest.mark.parametrize('operation,options', [('simulate_batch', {'workers': True}), ('simulate_batch', {'workers': 33}),
    ('simulate_batch', {'diagnostic_every': -1}), ('simulate_batch', {'diagnostic_every': 0.5}),
    ('run_science_batch', {'workers': False}), ('run_science_batch', {'enabled': 'false'})])
def test_invalid_limits_rejected_before_any_calls(ready_evaluation, operation, options):
    data = ready_evaluation
    with pytest.raises(PlannerError, match='CONFIG_INVALID|BUDGET_INVALID'):
        getattr(evaluation, operation)(data.planner, data.selected, **options)
    assert not data.calls


@pytest.mark.parametrize('valid', [True, False])
def test_spacecraft_preflight_is_owned_by_adapter_and_cached_without_running_native(valid):
    from planner.plugins.training.graph_transformer.environment.adapters import (
        SpacecraftTrainingDomain,
    )
    from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
    from soap_adapter.contracts import SimulationResult, SimulationStatus
    adapter, validations, calls = SpacecraftTrainingDomain(), evaluation.ValidationCache(), []
    def validate(payload, *, native, cancelled=None):
        assert cancelled is callback
        calls.append((deepcopy(payload), native))
        return SimulationResult(ok=valid, status=SimulationStatus.SUCCESS if valid else SimulationStatus.INPUT_INVALID, run_id='literal-validation')
    callback = lambda: False
    twin = NS(adapter=SoapAdapter(NS(validate=validate)), cancelled=callback)
    intent = NS(snapshot=NS(config={'soap_payload': {'fixture': 1}}))
    for _ in range(2):
        label = {'provenance': {'runtime_engines': {'twin': {'passport': {'fixture_version': 1}}}}, 'full_native_calls': 0}
        if valid:
            adapter.prepare_rollout(None, twin, intent, validations, label)
            assert label['full_native_calls'] == 1
        else:
            with pytest.raises(PlannerError, match='SOAP_TEMPLATE_INVALID'):
                adapter.prepare_rollout(None, twin, intent, validations, label)
            assert label['full_native_calls'] == 0
        assert label['provenance']['validation']['ok'] is valid
        assert label['provenance']['soap_payload_hash'] is None
        assert len(label['provenance']['soap_template_hash']) == 64
    assert calls == [({'fixture': 1}, True)]


@pytest.mark.parametrize('retain', [False, True])
def test_spacecraft_raw_outputs_keep_hash_and_optional_cas_reference(ready_evaluation, tmp_path, retain):
    import json

    from planner.plugins.training.graph_transformer.environment.adapters import (
        SpacecraftTrainingDomain,
    )
    from planner.storage.local_project_store import file_digest
    data = ready_evaluation
    path = tmp_path/'literal-telemetry.txt'
    path.write_text('small prepared record')
    actual_input = tmp_path/'input.json'
    actual_input.write_text('{"commands": ["fixture"]}')
    metadata = tmp_path/'run-provenance.json'
    saved_manifest = {'inputs_unchanged': True, 'before': {'input_sha256': file_digest(actual_input)}}
    metadata.write_text(json.dumps(saved_manifest))
    result = tmp_path/'result.json'
    result.write_text('{"ok": true}')
    native = {'ok': True, 'status': 'SUCCESS', 'run_id': 'fixture', 'release': 'v-fixture', 'commit': 'a'*40,
        'artifacts': {'telemetry': str(path), 'input': str(actual_input), 'provenance': str(metadata), 'result': str(result)}}
    execution = NS(provenance={'soap_result': SimulatorResultEnvelope.from_native(native, simulator='soap').to_dict()})
    label = {'provenance': {}}
    SpacecraftTrainingDomain().retain_rollout_outputs(data.planner, execution, label, retain_raw=retain)
    item = label['provenance']['output_artifacts']['telemetry']
    assert item['sha256'] == file_digest(path) and item['size_bytes'] == path.stat().st_size
    assert ('reference' in item) is retain
    assert label['provenance']['soap_payload_hash'] == file_digest(actual_input)
    assert label['provenance']['soap'] == {'run_id': 'fixture', 'release': 'v-fixture', 'commit': 'a'*40}
    for kind in ('input', 'provenance', 'result'):
        assert label['provenance']['output_artifacts'][kind]['reference']['sha256']
    assert label['provenance']['soap_execution'] == saved_manifest
    # Даже без raw телеметрии фактический native input доступен после переноса.
    from planner.domain import ArtifactRef
    ref = ArtifactRef.from_dict(label['provenance']['output_artifacts']['input']['reference'])
    assert data.planner.artifact_store.read_artifact(data.planner.project.name, ref) == actual_input.read_bytes()
    assert not data.calls


def test_rollout_passport_keeps_actual_hashes_and_called_engines(ready_evaluation):
    data = ready_evaluation
    simulated = data.planner.simulate_training(data.selected)
    evaluated = data.planner.run_science_generator(simulated)
    for row in rows(data, evaluated):
        plan = read_json(data.planner, row['reference'])
        label = read_json(data.planner, row['evaluation_ref'])
        provenance = label['provenance']
        instance = read_json(data.planner, plan['instance_ref'])
        assert provenance['instance_hash'] == plan['instance_ref']['sha256'] != row['instance_id']
        assert provenance['instance_ref'] == plan['instance_ref']
        assert provenance['plan_record_hash'] == row['reference']['sha256']
        assert provenance['plan_ref'] == row['reference']
        assert provenance['sampled_parameters'] == instance['sampled_parameters'] and provenance['seed'] == plan['seed']
        assert provenance['training_adapter']['implementation']['files']['module']
        for kind, record in provenance['runtime_engines'].items():
            assert record['call_status'] == 'returned'
            assert record['passport']['spec']['name'] == 'fixture-' + kind
            assert record['passport']['spec']['plugin_version'] == '1.0'
            assert record['passport']['inputs'] == {'asset': 'first'}
            assert record['passport']['model_inputs'] == {'input': 'first', 'domain': 'laboratory'}


@pytest.mark.parametrize('kind', ['twin', 'observation', 'science'])
@pytest.mark.parametrize('change', ['engine_versions', 'engine_inputs', 'context_inputs'])
def test_actual_factory_versions_and_inputs_invalidate_only_relevant_stage(ready_evaluation, kind, change):
    data = ready_evaluation
    selected = replace_rows(data, data.selected, rows(data, data.selected)[:1])
    simulated = evaluation.simulate_batch(data.planner, selected)
    first = simulated if kind == 'twin' else evaluation.run_science_batch(data.planner, simulated)
    old_row = rows(data, first)[0]
    original = read_json(data.planner, old_row['evaluation_ref'])
    getattr(data, change)[kind] = '2.0'
    # software_manifest и исходный registry намеренно не меняются: важно,
    # что новый экземпляр фабрики исполнит другой код/внешний вход.
    second = (evaluation.simulate_batch(data.planner, selected) if kind == 'twin'
              else evaluation.run_science_batch(data.planner, simulated))
    new_row = rows(data, second)[0]
    assert new_row['evaluation_ref'] != old_row['evaluation_ref']
    assert len([c for c in data.calls if c[0] == 'twin']) == (2 if kind == 'twin' else 1)
    assert read_json(data.planner, old_row['evaluation_ref']) == original
    updated = read_json(data.planner, new_row['evaluation_ref'])
    assert updated['provenance']['runtime_engines'][kind] != original['provenance']['runtime_engines'][kind]


@pytest.mark.parametrize('kind', ['twin', 'observation', 'science'])
def test_changing_external_input_during_call_aborts_without_cache(ready_evaluation, kind):
    data = ready_evaluation
    selected = replace_rows(data, data.selected, rows(data, data.selected)[:1])
    simulated = evaluation.simulate_batch(data.planner, selected) if kind != 'twin' else None
    data.change_during = kind
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
        if kind == 'twin': evaluation.simulate_batch(data.planner, selected)
        else: evaluation.run_science_batch(data.planner, simulated)
    path = data.planner.run_directory / ('simulation-checkpoints' if kind == 'twin' else 'science-checkpoints')
    assert not list(path.glob('*.json'))


def test_soap_preflight_cache_distinguishes_twin_passports():
    from planner.plugins.training.graph_transformer.environment.adapters import (
        SpacecraftTrainingDomain,
    )
    from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
    from soap_adapter.contracts import SimulationResult, SimulationStatus
    adapter, validations, calls = SpacecraftTrainingDomain(), evaluation.ValidationCache(), []
    def validate(payload, *, native, cancelled=None):
        calls.append(1)
        return SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id='literal-validation')
    twin = NS(adapter=SoapAdapter(NS(validate=validate)))
    intent = NS(snapshot=NS(config={'soap_payload': {'fixture': 1}}))
    for version in (1, 1, 2):
        label = {'provenance': {'runtime_engines': {'twin': {'passport': {'version': version}}}}}
        adapter.prepare_rollout(None, twin, intent, validations, label)
    assert len(calls) == 2


def test_nonfinite_engine_passport_is_rejected_before_model_call(ready_evaluation):
    data = ready_evaluation
    data.engine_inputs['twin'] = float('nan')
    with pytest.raises(PlannerError, match='ENGINE_PROVENANCE_INVALID'):
        evaluation.simulate_batch(data.planner, data.selected)
    assert not data.calls


def test_failed_nominal_l3_invokes_native_retention_hook(ready_evaluation, monkeypatch):
    data = ready_evaluation
    data.fail = 'twin'
    def retain(self, planner, twin, label):
        label['provenance']['native_failure_fixture'] = 'retained'
    monkeypatch.setattr(FixtureTrainingDomain, 'retain_rollout_failure', retain, raising=False)
    result = evaluation.simulate_batch(data.planner, data.selected)
    for row in rows(data, result):
        label = read_json(data.planner, row['evaluation_ref'])
        assert label['status'] == 'evaluation_error' and label['simulation_success'] is None
        assert label['provenance']['native_failure_fixture'] == 'retained'


@pytest.mark.parametrize('damage', ['changed', 'hash'])
def test_soap_changed_input_receipt_cannot_be_used_as_label(ready_evaluation, tmp_path, damage):
    import json

    from planner.plugins.training.graph_transformer.environment.adapters import (
        SpacecraftTrainingDomain,
    )
    from planner.storage.local_project_store import file_digest
    path = tmp_path / 'input.json'
    path.write_text('{}')
    receipt = tmp_path / 'run-provenance.json'
    receipt.write_text(json.dumps({'inputs_unchanged': damage != 'changed',
        'before': {'input_sha256': 'bad' if damage == 'hash' else file_digest(path)}}))
    native = {'ok': True, 'status': 'SUCCESS', 'run_id': 'fixture',
              'artifacts': {'input': str(path), 'provenance': str(receipt)}}
    execution = NS(provenance={'soap_result': SimulatorResultEnvelope.from_native(native, simulator='soap').to_dict()})
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
        SpacecraftTrainingDomain().retain_rollout_outputs(ready_evaluation.planner, execution, {'provenance': {}}, retain_raw=False)
    assert not ready_evaluation.calls
