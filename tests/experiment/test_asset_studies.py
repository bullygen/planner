"""Two independent six-second resource worlds with joint contact admission.

The test scheduler fixes declared windows; the twin only runs the real resource
model. Neither fixture claims native dynamics or substitutes for mission tests.
"""

from copy import deepcopy

import pytest
from spacecraft.test_solar_observation import solar_plan

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import default_registry, engine_spec
from mission_planner.domain import (
    Action,
    DynamicConstraintFeedback,
    ExperimentIntent,
    ObservationGoal,
    ScheduleCandidate,
    TimeWindow,
    TwinRunResult,
)
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.asset_studies import read_study, shared_resource_check, study_product
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.scenarios.spacecraft.solar_monitor import solar_monitor_study
from mission_planner.storage.local_project_store import ProjectStore


class FixedScheduler:
    SCENARIOS = ('spacecraft',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'fixed-study-control', physical_checks=False)

    def check(self, schedule, *, twin, revalidate_block_configuration=False):
        return check_schedule(schedule)

    def repair(self, schedule, feedback):
        raise NotImplementedError('Fixture фиксированных размещений не выполняет ремонт')

    def plan(self, intent):
        actions = [Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
            start_s=goal.windows[0].start_s, duration_s=goal.duration_s,
            resources=list(goal.resources), parameters=deepcopy(goal.parameters)) for goal in intent.goals.get_items()]
        return check_schedule(ScheduleCandidate(name='fixed-' + intent.name, scenario=intent.scenario.clone(),
            goals=intent.goals.clone(), actions=actions))


class ResourceControlTwin:
    SCENARIOS = ('spacecraft',)

    def __init__(self):
        self.calls = 0
        self.spec = engine_spec(type(self), 'twin', 'resource-study-control', native_dynamics=False)

    def simulate_nominal(self, plan, seed=42):
        self.calls += 1
        errors, trace, final = spacecraft_resource_trace(plan)
        return TwinRunResult(name='resources-' + plan.name, schedule=plan.clone(), success=not errors,
            executed_actions=[action.clone() for action in plan.actions], telemetry=trace,
            final_state={'resources': final}, feedback=DynamicConstraintFeedback(name='resource-check', violations=errors),
            fidelity='resource_model_control', provenance={'source_kind': 'synthetic', 'native_dynamics': False})


def inputs():
    values = []
    for role, send_start, send_duration, charge in [('main', 2., 4., 60.), ('oaim', 0., 6., 50.)]:
        plan = solar_plan()
        plan.scenario.profile.scheduler = 'fixed-study-control'
        plan.scenario.profile.twin = 'resource-study-control'
        plan.scenario.config['science']['solar']['context']['instrument_id'] = role + '-imager'
        plan.scenario.config['resources']['battery']['initial_charge_ah'] = charge
        goal = plan.goals.get('observe')
        goal.resources = ['imager']; goal.windows = [TimeWindow(name='acquire', start_s=0., end_s=2.)]
        send = plan.actions[1]
        plan.goals.add(ObservationGoal(name='send', target_id=send.target_id, kind=send.kind, duration_s=send_duration,
            windows=[TimeWindow(name='contact', start_s=send_start, end_s=send_start + send_duration)],
            resources=['contact'], parameters=deepcopy(send.parameters)))
        values.append(ExperimentIntent(name=role, scenario=plan.scenario, goals=plan.goals, seed=17))
    return values


def make_study(*, shared=False, native=False):
    main, oaim = inputs()
    names = ['station', 'station'] if shared else ['main-link', 'oaim-link']
    return solar_monitor_study(main, oaim, study_id='two-independent-worlds',
        shared_resources={name: {'capacity': 1., 'unit': '1'} for name in names},
        shared_bindings={role: {'contact': name} for role, name in zip(('main', 'oaim'), names, strict=True)},
        required_scopes=['structural', 'model_feasible', 'science_evaluated'] + (['SOAP_dynamic'] if native else []),
        assumptions=['Independent resource worlds, explicit station identities, no inter-asset dynamics'])


def planner(tmp_path):
    store = ProjectStore(tmp_path)
    registry = default_registry(); twin = ResourceControlTwin()
    registry.register(FixedScheduler()); registry.register(twin)
    return MissionPlanner(store.create('assets'), artifact_store=store, registry=registry), store, twin


def test_registered_task_keeps_two_resource_states_and_two_detection_latencies(tmp_path):
    mp, store, twin = planner(tmp_path)
    main, oaim = inputs()
    for item in (main, oaim):
        mp.project.add_item(item)
    original = [item.to_dict() for item in (main, oaim)]
    config = make_study().data
    product = mp.run_task(mp.project, task='create_asset_study', **{key: config[key]
        for key in ('study_id', 'shared_resources', 'required_scopes', 'assumptions')},
        assets=[{'asset_id': role, 'role': role, 'intent_name': role, 'shared_bindings': {'contact': role + '-link'}}
                for role in ('main', 'oaim')])
    store.save('assets', mp.project)
    mp = MissionPlanner(store.open('assets'), artifact_store=store, registry=mp.registry)
    frozen = mp.materialize(mp.project.get_item(product.name))
    assert read_study(frozen)[0]['study_id'] == config['study_id']
    result = mp.materialize(mp.run_task(frozen, task='evaluate_asset_study'))
    rows = result.data['assets']
    assert result.data['status'] == 'VALID' and result.data['execution_admitted']
    assert twin.calls == 2
    assert [row['metrics']['mean_first_delivered_detection_delay_s'] for row in rows] == [4.5, 3.5]
    states = [mp.materialize(mp.project.get_item(row['execution_name'])).final_state['resources'] for row in rows]
    assert states[0]['battery_charge_ah'] - states[1]['battery_charge_ah'] == pytest.approx(10.)
    assert all('SOAP_dynamic' not in row['verified_scopes'] for row in rows)
    assert not result.data['hardware_certified']
    assert [mp.materialize(mp.project.get_item(role)).to_dict() for role in ('main', 'oaim')] == original


def test_shared_station_conflict_stops_both_twins_before_execution(tmp_path):
    mp, _, twin = planner(tmp_path); product = make_study(shared=True); mp.project.add_item(product)
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['status'] == 'INVALID' and not report['execution_admitted'] and twin.calls == 0
    assert {row['code'] for row in report['shared_resources']['violations']} == {'RESOURCE_CAPACITY'}
    assert {row['asset_id'] for row in report['shared_resources']['booking_sources'].values()} == {'main', 'oaim'}
    assert all(row['execution_name'] is None and row['status'] == 'UNKNOWN' for row in report['assets'])


def test_resource_control_cannot_satisfy_requested_native_scope(tmp_path):
    mp, _, twin = planner(tmp_path); product = make_study(native=True); mp.project.add_item(product)
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['status'] == 'UNKNOWN' and twin.calls == 2
    assert all(row['missing_scopes'] == ['SOAP_dynamic'] for row in report['assets'])


@pytest.mark.parametrize('require_science', [False, True])
def test_engineering_study_does_not_enable_science_implicitly(tmp_path, monkeypatch, require_science):
    mp, _, twin = planner(tmp_path)
    config = make_study().data
    for asset in config['assets']:
        asset['intent']['scenario']['profile']['observation'] = ''
        asset['intent']['scenario']['profile']['science'] = ''
    config['required_scopes'] = ['structural', 'model_feasible'] + (['science_evaluated'] if require_science else [])
    product = study_product(**{key: config[key] for key in (
        'study_id', 'assets', 'shared_resources', 'required_scopes', 'assumptions', 'planning')})
    mp.project.add_item(product)
    def no_science(*args, **kwargs):
        raise AssertionError('Научная генерация выключена')
    monkeypatch.setattr(mp, 'synthesize', no_science)
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['execution_admitted'] and twin.calls == 2
    assert report['status'] == ('UNKNOWN' if require_science else 'VALID')
    assert all(row['dataset_name'] is None and row['science_name'] is None for row in report['assets'])
    assert all(row['metrics'] == {} for row in report['assets'])


def test_shared_station_unavailability_is_checked_before_science(tmp_path):
    mp, _, twin = planner(tmp_path); source = deepcopy(make_study().data)
    source['shared_resources']['main-link']['availability_s'] = [[0., 1.]]
    product = study_product(**{key: value for key, value in source.items() if key != 'schema_version'})
    mp.project.add_item(product)
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert any(row['code'] == 'RESOURCE_UNAVAILABLE' for row in report['shared_resources']['violations'])
    assert not report['execution_admitted'] and twin.calls == 0


def test_changed_snapshot_and_inconsistent_epoch_are_rejected():
    product = make_study()
    product.data['assets'][0]['intent']['scenario']['seed'] += 1
    with pytest.raises(PlannerError, match='ASSET_STUDY_CHANGED'):
        read_study(product)
    source = deepcopy(make_study().data)
    source['assets'][1]['intent']['scenario']['epoch_utc'] = '2026-01-02T00:00:00Z'
    with pytest.raises(PlannerError, match='ASSET_CLOCK_MISMATCH'):
        study_product(**{key: value for key, value in source.items() if key != 'schema_version'})


def test_solar_assets_cannot_accidentally_share_an_instrument_noise_identity():
    main, oaim = inputs()
    oaim.scenario.config['science']['solar']['context']['instrument_id'] = 'main-imager'
    with pytest.raises(PlannerError, match='SOLAR_ASSET_INVALID'):
        solar_monitor_study(main, oaim, study_id='bad', shared_resources={},
                            shared_bindings={'main': {}, 'oaim': {}}, assumptions=['synthetic'])


def test_common_resource_units_and_adjacent_bookings_use_existing_contract():
    product = make_study(shared=True)
    value, intents = read_study(product)
    plans = [FixedScheduler().plan(intent) for intent in intents]
    for plan, start in zip(plans, (0., 1.), strict=True):
        action = next(a for a in plan.actions if a.goal_id == 'send')
        action.start_s = start; action.duration_s = 1.
        action.parameters['resource_demands'] = {'contact': 2000.}
        plan.scenario.config['concurrent_actions'] = {'resource_limits': {'contact': {'capacity': 2000., 'unit': 'bit/s'}},
                                                     'compatible_pairs': []}
    value['shared_resources']['station'] = {'capacity': 2., 'unit': 'kbit/s'}
    assert shared_resource_check(value, plans)['status'] == 'VALID'
    next(a for a in plans[1].actions if a.goal_id == 'send').start_s = .5
    conflict = shared_resource_check(value, plans)
    assert conflict['status'] == 'INVALID'
    assert conflict['violations'][0]['observed'] == {'load': 4., 'unit': 'kbit/s'}
    value['shared_resources']['station']['unit'] = 's'
    with pytest.raises(PlannerError, match='UNIT_INCOMPATIBLE'):
        shared_resource_check(value, plans)


def test_joint_projection_obeys_cancellation_without_starting_a_twin():
    value, intents = read_study(make_study())
    plans = [FixedScheduler().plan(intent) for intent in intents]
    def cancel():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        shared_resource_check(value, plans, control_check=cancel)
