"""Joint first-fit contacts, local recheck and unchanged frozen scientific inputs."""

from copy import deepcopy

import pytest
from tests.planner.experiment.test_asset_studies import FixedScheduler
from tests.planner.experiment.test_asset_studies import make_study
from tests.planner.experiment.test_asset_studies import planner

from planner.domain import DataProduct, TimeWindow
from planner.errors import PlannerError
from planner.plugins.experiment.asset_studies import read_study
from planner.plugins.experiment.asset_studies import shared_bookings
from planner.plugins.experiment.asset_studies import study_product
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.shared_contacts import coordinate_contacts
from planner.storage.local_project_store import digest


def flexible_study(*, order=('main', 'oaim'), max_checks=20, window=(2., 6.), duration=2.):
    value, intents = read_study(make_study(shared=True))
    for row, intent in zip(value['assets'], intents, strict=True):
        goal = intent.goals.get('send')
        goal.duration_s = duration
        goal.windows = [TimeWindow(name='contact-opportunity', start_s=window[0], end_s=window[1])]
        row['intent'] = intent.to_dict()
    value['planning'] = {'method': 'shared_contact_greedy', 'max_checks': max_checks,
                         'order': [{'asset_id': asset, 'goal_id': 'send'} for asset in order]}
    return study_product(**{key: item for key, item in value.items() if key != 'schema_version'})


def evaluate(tmp_path, product):
    mp, _, twin = planner(tmp_path)
    mp.project.add_item(product)
    result = mp.materialize(mp.run_task(product, task='evaluate_asset_study'))
    return result.data, mp, twin


def test_joint_contacts_resolve_collision_and_measure_the_late_delivery(tmp_path):
    product = flexible_study(); original = product.to_dict()
    report, mp, twin = evaluate(tmp_path, product)
    assert report['status'] == 'VALID' and report['execution_admitted'] and twin.calls == 2
    assert [(row['asset_id'], row['start_s']) for row in report['planning']['placements']] == [('main', 2.), ('oaim', 4.)]
    assert report['planning']['candidate_checks'] == 3
    assert report['shared_resources']['status'] == 'VALID'
    assert not report['planning']['optimality_proven']
    rows = {row['asset_id']: row for row in report['assets']}
    assert rows['main']['metrics']['delivered_event_fraction'] == 1.
    assert rows['oaim']['metrics']['delivered_event_fraction'] == 0.
    assert rows['main']['metrics']['mean_first_delivered_detection_delay_s'] == 4.5
    assert rows['oaim']['metrics']['mean_first_delivered_detection_delay_s'] is None
    assert all(row['initial_schedule_name'] != row['schedule_name'] for row in rows.values())
    assert mp.materialize(mp.project.get_item(product.name)).to_dict() == original


def test_declared_order_changes_the_receiver_outcome_without_changing_the_source(tmp_path):
    report, mp, _ = evaluate(tmp_path, flexible_study(order=('oaim', 'main')))
    rows = {row['asset_id']: row for row in report['assets']}
    assert [(row['asset_id'], row['start_s']) for row in report['planning']['placements']] == [('oaim', 2.), ('main', 4.)]
    assert rows['oaim']['metrics']['delivered_event_fraction'] == 1.
    assert rows['main']['metrics']['delivered_event_fraction'] == 0.
    measurements = [mp.materialize(mp.project.get_item(row['dataset_name'])).records for row in rows.values()]
    assert all(records[0]['signal'] == 6. for records in measurements)


@pytest.mark.parametrize('kwargs,reason,checks', [
    ({'max_checks': 1}, 'candidate_budget_exhausted', 1),
    ({'window': (2., 4.)}, 'no_placement_in_greedy_order', 2)])
def test_failed_search_never_starts_twins_or_claims_mission_infeasibility(tmp_path, kwargs, reason, checks):
    product = flexible_study(**kwargs); original = product.to_dict()
    report, _, twin = evaluate(tmp_path, product)
    assert report['status'] == 'UNKNOWN' and not report['execution_admitted'] and twin.calls == 0
    assert report['planning']['failure_reason'] == reason
    assert report['planning']['candidate_checks'] == checks
    assert not report['planning']['infeasibility_proven']
    assert product.to_dict() == original


def test_station_availability_and_per_asset_time_grids_are_both_respected(tmp_path):
    value, intents = read_study(flexible_study(duration=1.))
    value['shared_resources']['station']['availability_s'] = [[2.5, 6.]]
    intents[1].scenario.time_quantum_s = 2.
    value['assets'][1]['intent'] = intents[1].to_dict()
    product = study_product(**{key: item for key, item in value.items() if key != 'schema_version'})
    report, _, twin = evaluate(tmp_path, product)
    assert report['status'] == 'VALID' and twin.calls == 2
    assert [row['start_s'] for row in report['planning']['placements']] == [3., 4.]


def test_locked_contact_cannot_be_moved_by_the_coordinator(tmp_path):
    value, intents = read_study(flexible_study())
    plan = FixedScheduler().plan(intents[0])
    contact = next(action for action in plan.actions if action.goal_id == 'send')
    intents[0].scenario.config['locked_actions'] = [contact.to_dict()]
    value['assets'][0]['intent'] = intents[0].to_dict()
    product = study_product(**{key: item for key, item in value.items() if key != 'schema_version'})
    mp, _, twin = planner(tmp_path); mp.project.add_item(product)
    response = mp.run_task(product, task='evaluate_asset_study', raise_on_error=False)
    assert not response.ok and '1194_SHARED_CONTACT_UNSUPPORTED' in response.error
    assert twin.calls == 0


def test_contact_selector_uses_event_boundaries_on_a_billion_second_window():
    value, intents = read_study(flexible_study())
    for row, intent in zip(value['assets'], intents, strict=True):
        intent.scenario.horizon_s = 1e9
        intent.goals.get('send').windows = [TimeWindow(name='long-window', start_s=2., end_s=1e9)]
        row['intent'] = intent.to_dict()
    plans = [FixedScheduler().plan(intent) for intent in intents]
    bookings, sources = shared_bookings(value, plans)
    _, report = coordinate_contacts(value, intents, plans, bookings, sources)
    assert report['status'] == 'VALID' and report['candidate_checks'] == 3
    assert [row['start_s'] for row in report['placements']] == [2., 4.]
    # Only the contact selector ran; a billion-second resource/native simulation did not.


def test_duplicate_contact_and_noninteger_search_budget_are_rejected():
    value = deepcopy(flexible_study().data)
    value['planning']['order'].append(deepcopy(value['planning']['order'][0]))
    with pytest.raises(PlannerError, match='ASSET_PLANNING_INVALID'):
        study_product(**{key: item for key, item in value.items() if key != 'schema_version'})
    with pytest.raises(PlannerError, match='ASSET_PLANNING_INVALID'):
        flexible_study(max_checks=True)


def test_legacy_independent_snapshot_keeps_its_hash_and_behavior(tmp_path):
    product = make_study()
    data = product.to_dict()
    del data['data']['planning']
    data['data_schema']['required'].remove('planning')
    data['provenance']['study_hash'] = digest(data['data'])
    legacy = DataProduct.from_dict(data); original = legacy.to_dict()
    report, _, twin = evaluate(tmp_path, legacy)
    assert report['status'] == 'VALID' and twin.calls == 2
    assert report['planning']['method'] == 'independent'
    assert legacy.to_dict() == original


def test_changed_unselected_contact_is_caught_by_the_final_joint_check(tmp_path, monkeypatch):
    product = flexible_study(order=('main',))
    mp, _, twin = planner(tmp_path); mp.project.add_item(product)
    engine = mp.registry.resolve('scheduler', read_study(product)[1][0].scenario)
    original = engine.plan
    calls = {}
    def moved_reservation(intent):
        plan = original(intent)
        instrument = intent.scenario.config['science']['solar']['context']['instrument_id']
        calls[instrument] = calls.get(instrument, 0) + 1
        if calls[instrument] == 2 and instrument == 'oaim-imager':
            next(action for action in plan.actions if action.goal_id == 'send').start_s = 4.
            plan = check_schedule(plan)
        return plan
    monkeypatch.setattr(engine, 'plan', moved_reservation)
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['planning']['status'] == 'VALID'
    assert calls == {'main-imager': 2, 'oaim-imager': 2}
    assert report['shared_resources']['status'] == report['status'] == 'INVALID'
    assert not report['execution_admitted'] and twin.calls == 0


def test_local_planner_cannot_silently_replace_a_selected_contact(tmp_path, monkeypatch):
    product = flexible_study()
    mp, _, twin = planner(tmp_path); mp.project.add_item(product)
    engine = mp.registry.resolve('scheduler', read_study(product)[1][0].scenario)
    original = engine.plan
    calls = {}
    def inconsistent_output(intent):
        plan = original(intent)
        instrument = intent.scenario.config['science']['solar']['context']['instrument_id']
        calls[instrument] = calls.get(instrument, 0) + 1
        if calls[instrument] == 2 and instrument == 'main-imager':
            if change_goal:
                plan.goals.get('send').windows = [TimeWindow(name='changed-output-contract', start_s=2., end_s=6.)]
            next(action for action in plan.actions if action.goal_id == 'send').start_s = 3.
            plan = check_schedule(plan)
        return plan
    monkeypatch.setattr(engine, 'plan', inconsistent_output)
    change_goal = True
    response = mp.run_task(product, task='evaluate_asset_study', raise_on_error=False)
    assert not response.ok and '1131_SCHEDULER_GOALS_CHANGED' in response.error
    assert twin.calls == 0

    calls.clear()
    change_goal = False
    report = mp.materialize(mp.run_task(product, task='evaluate_asset_study')).data
    assert report['planning']['failure_reason'] == 'chosen_contact_changed_by_local_planner'
    assert report['status'] == 'UNKNOWN' and not report['execution_admitted'] and twin.calls == 0
