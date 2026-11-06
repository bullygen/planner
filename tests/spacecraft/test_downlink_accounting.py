"""Программный учёт объёмов: шесть секунд, без SOAP, L4 и массивов наблюдений."""

import pytest

from mission_planner.domain import Action
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.outer.spacecraft.spacecraft_metrics import summarize
from application.test_execution_objectives import execution
from spacecraft.test_spacecraft_resource_contracts import schedule


def downlink(name, channel, rate=8., *, mode='independent', group=0, **parameters):
    return Action(name=name, goal_id=name, target_id='', kind='downlink_' + channel,
                  start_s=0., duration_s=6., parameters={
                      'channel_rates_bps': [rate], 'data_mode': mode,
                      'group_fractions': [float(i == group) for i in range(7)], **parameters})


@pytest.mark.parametrize('mode,expected', [('independent', (6., 12., 18.)), ('duplicate', (6., 6., 6.))])
def test_combined_channel_counts_follow_explicit_ids_and_unique_data(mode, expected):
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 30.
    plan.actions = [downlink('dual', 'dual', mode=mode)]
    plan.actions[0].parameters.update(channel_ids=['b', 'a'], channel_rates_bps=[16., 8.])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors
    assert (sum(r['downlink_a_bytes'] for r in rows), sum(r['downlink_b_bytes'] for r in rows),
            sum(sum(r['sent_bytes']) for r in rows)) == expected
    assert final['storage_used_bytes'][0] == 30. - expected[2]
    assert all(not r['downlink_accounting_unavailable_reasons'] for r in rows)
    assert final['downlink_states'][0]['channels'][0]['channel_id'] == 'b'


@pytest.mark.parametrize('failed', [(), ('a',), ('a', 'b')])
def test_shared_duplicate_copies_have_separate_channel_totals_without_double_read(failed):
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 3.
    plan.actions = [downlink(c, c, mode='duplicate', data_stream_id='one') for c in ('a', 'b')]
    _, rows, final = spacecraft_resource_trace(plan, failed_downlinks=failed)
    for c in ('a', 'b'):
        assert sum(r['downlink_' + c + '_bytes'] for r in rows) == (0. if c in failed else 3.)
    sent = 0. if len(failed) == 2 else 3.
    assert sum(sum(r['sent_bytes']) for r in rows) == sent
    assert final['storage_used_bytes'][0] == 3. - sent


def test_short_shared_queue_preserves_unique_total_without_inventing_channel_arbitration():
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 3.
    plan.actions = [downlink('a', 'a'), downlink('b', 'b')]
    _, rows, final = spacecraft_resource_trace(plan)
    assert rows[0]['downlink_a_bytes'] is None and rows[0]['downlink_b_bytes'] is None
    assert rows[0]['downlink_accounting_unavailable_reasons'] == ['shared_queue_arbitration_unspecified']
    assert sum(sum(r['sent_bytes']) for r in rows) == 3.
    assert final['storage_used_bytes'][0] == 0.
    assert rows[1]['downlink_a_bytes'] == rows[1]['downlink_b_bytes'] == 0.


def test_separate_ssd_queues_are_attributed_even_when_each_empties():
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][:2] = [1., 3.]
    plan.actions = [downlink('a', 'a'), downlink('b', 'b', group=1)]
    _, rows, _ = spacecraft_resource_trace(plan)
    assert sum(r['downlink_a_bytes'] for r in rows) == 1.
    assert sum(r['downlink_b_bytes'] for r in rows) == 3.


@pytest.mark.parametrize('buffer', [0., 10.])
def test_unbound_channel_reports_zero_only_when_nothing_was_sent(buffer):
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = buffer
    plan.actions = [downlink('unnamed', 'dual')]
    _, rows, _ = spacecraft_resource_trace(plan)
    for row in rows:
        assert row['downlink_a_bytes'] == row['downlink_b_bytes'] == (None if buffer else 0.)
        assert row['downlink_accounting_unavailable_reasons'] == (['channel_unbound'] if buffer else [])


def test_one_transmitter_cannot_serve_two_simultaneous_actions():
    plan = schedule()
    plan.actions = [downlink('first', 'a'), downlink('second', 'a')]
    with pytest.raises(PlannerError, match='DOWNLINK_CHANNEL_CONFLICT'):
        spacecraft_resource_trace(plan)


def test_channel_and_ssd_failures_stop_counts_at_event_boundaries():
    from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
    from spacecraft.test_spacecraft_data_failures import fault
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 30.
    plan.actions = [downlink('a', 'a'), downlink('b', 'b')]
    apply_failures(plan, [fault('downlink_a_failure', at=2.), fault(at=4., group_indices=[0])])
    _, rows, final = spacecraft_resource_trace(plan)
    assert [r['downlink_a_bytes'] for r in rows] == [2., 0., 0.]
    assert [r['downlink_b_bytes'] for r in rows] == [2., 2., 0.]
    assert sum(sum(r['sent_bytes']) for r in rows) == 6.
    assert final['storage_lost_buffered_bytes'][0] == 24.


def test_summary_includes_initial_buffer_denominator_units_and_producer():
    from mission_planner.plugins.twin.spacecraft.spacecraft_label_sources import sources
    twin = execution()
    for row, a, b in zip(twin.feedback.resource_profiles, (80., 160.), (0., 0.), strict=True):
        row.update(downlink_a_bytes=a, downlink_b_bytes=b)
    twin.telemetry_units['downlink_a_bytes'] = 'bit'
    result = summarize(twin)
    metrics = result['metrics']
    assert metrics['downlink_a_bytes'] == 30. and metrics['downlink_b_bytes'] == 0.
    assert metrics['downlink_input_bytes'] == 110.
    assert metrics['downlinked_input_fraction'] == pytest.approx(30/110)
    twin.metrics, twin.metric_units = metrics, result['metric_units']
    assert sources(twin)['execution']['downlinked_input_fraction']['producer'] == 'spacecraft.resource_summary'


@pytest.mark.parametrize('missing', ['absent', 'null'])
def test_summary_does_not_hide_missing_channel_interval(missing):
    twin = execution()
    twin.feedback.resource_profiles[0]['downlink_a_bytes'] = 10.
    if missing == 'null':
        twin.feedback.resource_profiles[1]['downlink_a_bytes'] = None
    metrics = summarize(twin)['metrics']
    assert metrics['downlink_a_bytes'] is None
    assert metrics['downlinked_bytes'] == 30.
    assert metrics['downlinked_input_fraction'] == pytest.approx(30/110)


def test_empty_input_has_zero_volume_and_undefined_percentage():
    twin = execution()
    twin.schedule.scenario.config['resources']['storage']['initial_used_bytes'] = [0., 0.]
    for row in twin.feedback.resource_profiles:
        row.update(generated_bytes=0., recorded_bytes=0., sent_bytes=[0., 0.], storage_used_bytes=[0., 0.])
    metrics = summarize(twin)['metrics']
    assert metrics['downlink_input_bytes'] == 0. and metrics['downlinked_bytes'] == 0.
    assert metrics['downlinked_input_fraction'] is None
