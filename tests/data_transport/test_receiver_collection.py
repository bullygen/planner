"""Receiver union, globally unique products, stream semantics and one-world lineage."""
from copy import deepcopy
import pytest
from experiment.test_asset_studies import inputs
from experiment.test_asset_studies import planner
from experiment.test_science_channels import CHANNELS
from experiment.test_science_channels import add_delivery
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import EngineProfile, MissionProject, ScenarioSnapshot
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.asset_studies import study_product
from mission_planner.plugins.experiment.data_transport.receiver_collection import combine_deliveries
from mission_planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_dataset
from mission_planner.plugins.experiment.asset_studies import study_product

def delivery(source, *, product='p', generated=2.0, received=4.0, size=20.0, initial=0.0, receiver='earth'):
    scene = ScenarioSnapshot(name=source, scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z', horizon_s=10.0, time_quantum_s=1.0, profile=EngineProfile(name='delivery', science='data_freshness'))
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': receiver, 'start_s': 0.0, 'end_s': 10.0, 'units': {'time': 's', 'volume': 'byte'}, 'receipt_history_complete': True, 'streams': [{'stream_id': 'images', 'initial_generated_at_s': initial, 'source_ref': 'initial:' + source}], 'products': [{'product_id': product, 'stream_id': 'images', 'generated_at_s': generated, 'size_bytes': size, 'deadline_s': 9.0, 'source_ref': 'acquisition:' + product}]}
    data = delivery_dataset(scene, context=context, receipts=[{'product_id': product, 'received_at_s': received, 'usable': True, 'source_ref': 'link:' + source}], schedule_hash='literal-schedule', source_ref=source, source_kind='synthetic')
    data.name = source
    return data

def merge(a, b, **options):
    return combine_deliveries([('a', a), ('b', b)], receiver_id='earth', world_ref='literal-world', **options)

def equivalent():
    return {'stream_mapping': {'a': {'images': 'common-images'}, 'b': {'images': 'common-images'}}, 'equivalence_source_ref': 'explicit same logical sequence assumption'}

def test_receiver_keeps_distinct_stream_clocks_and_has_no_spacecraft_state():
    a, b = (delivery('a'), delivery('b', product='q', generated=6.0, received=8.0, size=30.0))
    before = [a.to_dict(), b.to_dict()]
    data = merge(a, b)
    mp = MissionPlanner(MissionProject(name='receiver'))
    mp.project.add_item(data)
    result = mp.infer(data)
    assert result.metrics['unique_delivered_bytes'] == 50.0
    assert result.metrics['worst_stream_mean_age_s'] == pytest.approx(3.8)
    assert len(result.inference['streams']) == 2
    assert data.scenario.scenario == 'data_delivery'
    assert data.scenario.profile.twin == data.scenario.profile.scheduler == ''
    assert 'resources' not in data.scenario.config
    assert [a.to_dict(), b.to_dict()] == before

def test_explicit_stream_equivalence_combines_versions_instead_of_averaging_ages():
    a, b = (delivery('a'), delivery('b', product='q', generated=6.0, received=8.0, size=30.0))
    data = merge(a, b, **equivalent())
    result = DataFreshnessScienceEngine().infer(data)
    assert len(result.inference['streams']) == 1
    assert result.metrics['worst_stream_mean_age_s'] == 3.0
    assert result.metrics['worst_stream_maximum_age_s'] == 6.0
    assert result.metrics['unique_delivered_bytes'] == 50.0
    with pytest.raises(PlannerError, match='RECEIVER_STREAM_EQUIVALENCE_REQUIRED'):
        merge(a, b, stream_mapping=equivalent()['stream_mapping'])

def test_copies_count_once_and_source_order_does_not_change_the_catalogue():
    a, b = (delivery('a'), delivery('b', received=7.0))
    data = merge(a, b, **equivalent())
    result = DataFreshnessScienceEngine().infer(data)
    assert len(data.arrays['products']) == 1 and len(data.records) == 2
    assert result.metrics['unique_delivered_bytes'] == 20.0
    assert result.metrics['duplicate_usable_receipts'] == 1
    assert result.metrics['mean_delivery_latency_s'] == 2.0
    reverse = combine_deliveries([('b', b), ('a', a)], receiver_id='earth', world_ref='literal-world', **equivalent())
    assert data.to_dict() == reverse.to_dict()

def test_product_conflicts_and_wrong_receiver_are_not_silently_merged():
    with pytest.raises(PlannerError, match='RECEIVER_PRODUCT_CONFLICT'):
        merge(delivery('a'), delivery('b', size=21.0), **equivalent())
    with pytest.raises(PlannerError, match='RECEIVER_MISMATCH'):
        merge(delivery('a'), delivery('b', receiver='another'), **equivalent())

def test_non_delivery_channel_and_nonfinite_source_have_structured_errors():
    wrong = delivery('a')
    wrong.arrays['schema_version'] = 'other-measurements'
    with pytest.raises(PlannerError, match='DELIVERY_DATA_FORMAT_INVALID'):
        merge(wrong, delivery('b'))
    invalid = delivery('a')
    invalid.records[0]['received_at_s'] = float('nan')
    with pytest.raises(PlannerError, match='DELIVERY_DATA_INVALID'):
        merge(invalid, delivery('b'))

def test_unknown_initial_view_is_not_replaced_by_an_older_known_view():
    data = merge(delivery('a', initial=None), delivery('b', initial=-2.0), **equivalent())
    result = DataFreshnessScienceEngine().infer(data)
    assert data.arrays['streams'][0]['initial_generated_at_s'] is None
    assert result.metrics['worst_stream_mean_age_s'] is None
    assert result.metrics['worst_stream_final_age_s'] == 8.0
    resolved = merge(delivery('a', initial=None), delivery('b', initial=0.0), **equivalent())
    assert resolved.arrays['streams'][0]['initial_generated_at_s'] == 0.0

def test_collection_obeys_memory_admission_and_cancellation():
    with pytest.raises(PlannerError, match='SCIENCE_MEMORY_BUDGET'):
        merge(delivery('a'), delivery('b', product='q'), memory_limit_bytes=1)

    def stop():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        merge(delivery('a'), delivery('b', product='q'), control_check=stop)

def study(identifier):
    main, oaim = inputs()
    for asset, intent in (('main', main), ('oaim', oaim)):
        add_delivery(intent.scenario, intent.goals, asset=asset)
    return study_product(study_id=identifier, shared_resources={name: {'capacity': 1.0, 'unit': '1'} for name in ('main-link', 'oaim-link')}, required_scopes=['structural', 'model_feasible', 'science_evaluated'], assumptions=['Explicit independent model states'], assets=[{'asset_id': role, 'role': role, 'intent': value.to_dict(), 'shared_bindings': {asset: {'contact': asset + '-link'} for asset in ('main', 'oaim')}[role], **({'analysis_channels': {'main': CHANNELS, 'oaim': CHANNELS}[role]} if role in {'main': CHANNELS, 'oaim': CHANNELS} else {})} for role, value in (('main', main), ('oaim', oaim))])

def test_common_task_collects_materialized_sources_without_new_simulation(tmp_path):
    mp, store, twin = planner(tmp_path)
    mp.payload_threshold_bytes = 128
    source = study('same-world')
    mp.project.add_item(source)
    report = mp.run_task(source, task='evaluate_asset_study')
    assert twin.calls == 2
    store.save('assets', mp.project)
    mp = MissionPlanner(store.open('assets'), artifact_store=store, registry=mp.registry, payload_threshold_bytes=128)
    report = mp.project.get_item(report.name)
    before = mp.materialize(report).to_dict()
    collection = mp.run_task(report, task='collect_receiver_data', receiver_id='earth', sources={'main': 'delivery', 'oaim': 'delivery'})
    result = mp.materialize(mp.infer(collection))
    assert result.metrics['unique_delivered_bytes'] == 40.0
    assert result.metrics['worst_stream_mean_age_s'] == pytest.approx(14 / 6)
    assert len(result.inference['streams']) == 2 and twin.calls == 2
    assert result.provenance['receiver_collection']['source_study_status'] == 'VALID'
    assert mp.materialize(report).to_dict() == before

def test_omitted_asset_keeps_full_receiver_metrics_unknown(tmp_path):
    mp, _, twin = planner(tmp_path)
    source = study('partial-view')
    mp.project.add_item(source)
    report = mp.run_task(source, task='evaluate_asset_study')
    data = mp.run_task(report, task='collect_receiver_data', receiver_id='earth', sources={'main': 'delivery'})
    result = mp.infer(data)
    assert result.metrics['unique_delivered_bytes'] is None
    assert result.metrics['known_usable_delivered_bytes'] == 20.0
    assert result.provenance['receiver_collection']['omitted_asset_ids'] == ['oaim']
    assert twin.calls == 2

def test_alternative_world_cannot_supply_a_better_receipt(tmp_path):
    mp, _, twin = planner(tmp_path)
    reports = []
    for name in ('first-world', 'alternative-world'):
        source = study(name)
        mp.project.add_item(source)
        reports.append(mp.materialize(mp.run_task(source, task='evaluate_asset_study')))
    foreign = reports[0].data['assets'][0]['analysis_result_name']
    response = mp.run_task(reports[1], task='collect_receiver_data', receiver_id='earth', sources={'main': {'channel_id': 'delivery', 'analysis_name': foreign}, 'oaim': 'delivery'}, raise_on_error=False)
    assert not response.ok and 'RECEIVER_WORLD_MISMATCH' in response.error and (twin.calls == 4)

def test_equal_numerical_inputs_still_retain_distinct_asset_provenance(tmp_path):
    base = inputs()[0]
    source = study_product(study_id='equal-model-inputs', shared_resources={}, required_scopes=['structural', 'model_feasible', 'science_evaluated'], assumptions=['Identity control; not independent science samples'], assets=[{'asset_id': name, 'role': name, 'intent': deepcopy(base.to_dict()), 'shared_bindings': {}} for name in ('a', 'b')])
    mp, _, twin = planner(tmp_path)
    mp.project.add_item(source)
    report = mp.materialize(mp.run_task(source, task='evaluate_asset_study')).data
    rows = report['assets']
    assert twin.calls == 2 and rows[0]['schedule_hash'] == rows[1]['schedule_hash']
    assert rows[0]['execution_name'] != rows[1]['execution_name']
    contexts = [mp.materialize(mp.project.get_item(row['execution_name'])).schedule.provenance['asset_study_context'] for row in rows]
    assert [context['asset_id'] for context in contexts] == ['a', 'b']
