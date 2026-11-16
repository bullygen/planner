"""Solar detection and packet age from one saved execution, without repeated L3."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from experiment.test_asset_studies import inputs
from experiment.test_asset_studies import planner
from spacecraft.test_packet_observation import resource_execution
from spacecraft.test_solar_observation import solar_plan
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.asset_studies import read_study
from mission_planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
from mission_planner.plugins.science_channels import read_channel_result, validate_channels
from mission_planner.plugins.experiment.asset_studies import study_product
from mission_planner.storage.local_project_store import ProjectStore
CHANNELS = [{'channel_id': 'events', 'observation': 'solar_observation', 'science': 'solar_events'}, {'channel_id': 'delivery', 'observation': 'packet_delivery', 'science': 'data_freshness'}]

def add_delivery(scenario, goals, actions=(), *, asset='literal-asset', initial=0.0):
    scenario.config['science']['delivery'] = {'asset_id': asset, 'receiver_id': 'earth', 'generation_timestamp': 'acquisition_end', 'product_granularity': 'action_band', 'streams': [{'stream_id': 'solar-images', 'initial_generated_at_s': initial, 'source_ref': 'explicit-initial-state'}]}
    for item in [*goals.get_items(), *actions]:
        if item.parameters.get('produces_observations'):
            item.parameters.update(information_streams={'EUV': 'solar-images'}, delivery_deadline_s=5.0)

def execution_fixture(*, initial=0.0):
    plan = solar_plan()
    add_delivery(plan.scenario, plan.goals, plan.actions, initial=initial)
    return resource_execution(plan)

def test_common_task_keeps_source_and_both_scientific_results_with_save_open(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path)
    mp = MissionPlanner(store.create('channels'), artifact_store=store)
    execution = execution_fixture()
    mp.project.add_item(execution)
    original = execution.to_dict()
    monkeypatch.setattr(mp, 'simulate', lambda *args, **kwargs: pytest.fail('Analysis must not repeat L3'))
    product = mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS, seed=17)
    report = read_channel_result(mp.materialize(product))
    assert report['status'] == 'VALID' and (not report['hardware_certified'])
    assert report['source_execution_hash'] == execution.fingerprint()
    channels = {row['channel_id']: row for row in report['channels']}
    assert channels['events']['metrics']['mean_first_delivered_detection_delay_s'] == 4.5
    assert channels['delivery']['metrics']['unique_delivered_bytes'] == 20.0
    assert channels['delivery']['metrics']['worst_stream_mean_age_s'] == pytest.approx(14 / 6)
    assert all((row['l4_synthetic_runs'] == 1 for row in report['channels']))
    for row in report['channels']:
        data = mp.materialize(mp.project.get_item(row['dataset_name']))
        assert data.scenario.profile.observation == row['observation']
        assert data.scenario.profile.science == row['science']
        assert data.schedule_hash == report['source_schedule_hash']
        assert data.provenance['analysis_channel']['source_execution_hash'] == execution.fingerprint()
    assert execution.to_dict() == original
    store.save('channels', mp.project)
    mp = MissionPlanner(store.open('channels'), artifact_store=store)
    before = mp.project.fingerprint()
    saved = mp.project.get_item(product.name)
    assert mp.run_task(saved, task='science_channels_view') == report
    assert mp.project.fingerprint() == before

def test_unknown_age_does_not_disappear_behind_a_valid_event_result():
    execution = execution_fixture(initial=None)
    mp = MissionPlanner(MissionProject(name='unknown-age'))
    mp.project.add_item(execution)
    report = read_channel_result(mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS))
    assert report['status'] == 'UNKNOWN'
    assert [row['status'] for row in report['channels']] == ['VALID', 'UNKNOWN']
    assert report['channels'][1]['metrics']['worst_stream_mean_age_s'] is None
    assert report['channels'][0]['metrics']['delivered_event_fraction'] == 1.0

def test_all_channel_ids_are_resolved_before_first_generation(monkeypatch):
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='invalid-channel'))
    observer = mp.registry.resolve('observation', execution.schedule.scenario)
    monkeypatch.setattr(observer, 'generate', lambda *args, **kwargs: pytest.fail('No generation before complete preflight'))
    channels = deepcopy(CHANNELS)
    channels[1]['science'] = 'not-installed'
    response = mp.run_task(execution, task='analyze_execution_channels', channels=channels, raise_on_error=False)
    assert not response.ok and 'ENGINE_UNAVAILABLE' in response.error

def test_wrong_source_schedule_is_rejected(monkeypatch):
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='wrong-lineage'))
    observer = mp.registry.resolve('observation', execution.schedule.scenario)
    original = observer.generate

    def changed_source(*args, **kwargs):
        data = original(*args, **kwargs)
        data.schedule_hash = 'another-schedule'
        return data
    monkeypatch.setattr(observer, 'generate', changed_source)
    response = mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS, raise_on_error=False)
    assert not response.ok and 'OBSERVATION_RESULT_MISMATCH' in response.error

def test_duplicate_engines_and_extra_execution_fields_cannot_be_channels():
    for channels in ([CHANNELS[0], CHANNELS[0] | {'channel_id': 'duplicate'}], [CHANNELS[0] | {'twin': 'different-physics'}]):
        with pytest.raises(PlannerError, match='SCIENCE_CHANNEL_INVALID'):
            validate_channels(channels)

def test_changed_report_hash_is_rejected():
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='changed-report'))
    report = mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS)
    report.data['channels'][0]['metrics']['delivered_event_fraction'] = 0.123
    with pytest.raises(PlannerError, match='SCIENCE_CHANNEL_RESULT_CHANGED'):
        read_channel_result(report)

def test_two_assets_run_two_twins_and_four_channels(tmp_path):
    main, oaim = inputs()
    for asset, intent in (('main', main), ('oaim', oaim)):
        add_delivery(intent.scenario, intent.goals, asset=asset)
    product = study_product(study_id='two-assets-four-channels', shared_resources={name: {'capacity': 1.0, 'unit': '1'} for name in ('main-link', 'oaim-link')}, required_scopes=['structural', 'model_feasible', 'science_evaluated'], assumptions=['Synthetic independent states and explicit receiver clocks'], assets=[{'asset_id': role, 'role': role, 'intent': value.to_dict(), 'shared_bindings': {asset: {'contact': asset + '-link'} for asset in ('main', 'oaim')}[role], **({'analysis_channels': {'main': CHANNELS, 'oaim': CHANNELS}[role]} if role in {'main': CHANNELS, 'oaim': CHANNELS} else {})} for role, value in (('main', main), ('oaim', oaim))])
    mp, _, twin = planner(tmp_path)
    mp.project.add_item(product)
    assert all((len(asset['analysis_channels']) == 2 for asset in read_study(product)[0]['assets']))
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['status'] == 'VALID' and twin.calls == 2
    rows = report['assets']
    assert all((len(row['analysis_channels']) == 2 for row in rows))
    assert [row['metrics']['mean_first_delivered_detection_delay_s'] for row in rows] == [4.5, 3.5]
    assert [row['analysis_channels'][1]['metrics']['worst_stream_mean_age_s'] for row in rows] == pytest.approx([14 / 6, 2.0])
    assert all((row['analysis_channels'][1]['metrics']['unique_delivered_bytes'] == 20.0 for row in rows))

def test_freshness_engine_obeys_bound_run_control():
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='cancel-freshness'))
    product = mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS)
    data = mp.project.get_item(product.data['channels'][1]['dataset_name'])

    def cancelled():
        raise RuntimeError('cancelled')
    engine = DataFreshnessScienceEngine()
    engine.bind_run_control(SimpleNamespace(check=cancelled))
    with pytest.raises(RuntimeError, match='cancelled'):
        engine.infer(data)

def test_estimator_objective_status_is_not_lost_in_multichannel_execution(monkeypatch):
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='objective-status'))
    estimator = mp.registry.resolve('science', execution.schedule.scenario)
    monkeypatch.setattr(estimator, 'evaluation_status', lambda scenario, result: {'feasibility_reason': 'DECLARED_SCIENCE_OBJECTIVE_UNAVAILABLE'}, raising=False)
    product = mp.run_task(execution, task='analyze_execution_channels', channels=CHANNELS)
    report = read_channel_result(product)
    assert report['status'] == 'UNKNOWN'
    assert report['channels'][0]['check']['reason'] == 'DECLARED_SCIENCE_OBJECTIVE_UNAVAILABLE'
    assert report['channels'][1]['status'] == 'VALID'


def test_explicit_channel_scopes_keep_actual_times_and_do_not_choose_an_experiment(monkeypatch):
    from mission_planner.domain import Action, DynamicConstraintFeedback, EngineProfile, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate, TwinRunResult
    scene = ScenarioSnapshot(name='physical-world', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=20., time_quantum_s=1., profile=EngineProfile(name='physical'))
    goals = Goals(name='user-goals')
    for name in ('observe', 'receive'):
        goals.add(ObservationGoal(name=name, kind=name, target_id='target', duration_s=2.))
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                      start_s=3.+i*5, duration_s=2.) for i,g in enumerate(goals.get_items())]
    plan = ScheduleCandidate(name='actual-plan', scenario=scene, goals=goals, actions=actions)
    execution = TwinRunResult(name='saved-physical-result', schedule=plan, success=True,
        executed_actions=[a.clone() for a in actions], feedback=DynamicConstraintFeedback(name='saved'),
        telemetry=[{'time_s': 5., 'temperature_k': 280.}], final_state={'temperature_k': 281.})
    original = execution.to_dict()
    project = MissionProject(name='explicit-scopes');project.add_item(execution)
    mp = MissionPlanner(project)
    monkeypatch.setattr(mp, 'simulate', lambda *a, **k: pytest.fail('L4 must not replay L3'))
    channels = [{'channel_id': name, 'goal_ids': [name], 'domain': domain,
                 'observation': 'workflow_observation', 'science': 'workflow_science',
                 'science_config': {'user_assumption': name}}
                for name,domain in [('observe','svlbi'),('receive','spacecraft')]]
    report = read_channel_result(mp.run_task(execution, task='analyze_execution_channels', channels=channels))
    assert execution.to_dict() == original and report['status'] == 'UNKNOWN'
    for channel, row, action in zip(channels, report['channels'], actions, strict=True):
        data = mp.project.get_item(row['dataset_name'])
        assert row['metrics']['processed_records'] == 1
        assert data.scenario.scenario == channel['domain']
        assert data.scenario.config['science']['user_assumption'] == channel['channel_id']
        assert data.records[0]['start_s'] == action.start_s
        assert data.provenance['analysis_channel']['source_execution_hash'] == execution.fingerprint()


def test_unknown_scope_is_rejected_before_any_result_is_published():
    execution = execution_fixture()
    mp = MissionPlanner(MissionProject(name='scope-preflight'))
    mp.project.add_item(execution)
    before = mp.project.to_dict()
    channels = [CHANNELS[0], CHANNELS[1] | {'goal_ids': ['not-an-observation']}]
    response = mp.run_task(execution, task='analyze_execution_channels', channels=channels, raise_on_error=False)
    assert not response.ok and 'SCIENCE_CHANNEL_INVALID' in response.error
    assert mp.project.to_dict() == before
