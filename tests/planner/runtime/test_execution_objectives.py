"""L1: произвольный прибор и сводка КА по двум заданным отсчётам, без SOAP."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import Action, DynamicConstraintFeedback, MissionProject, ScheduleCandidate, TwinRunResult
from planner.errors import PlannerError
from planner.operations.workflow import objective_values
from planner.plugins.outer.spacecraft.spacecraft_metrics import normalization
from planner.plugins.outer.spacecraft.spacecraft_metrics import summarize
from planner.plugins.twin.spacecraft.telemetry.units import telemetry_units
from tests.fixtures.spacecraft import demo_intent


def execution():
    source = demo_intent(exposure_s=2., scan_count=1)
    snapshot = source.snapshot
    snapshot.horizon_s = 6.
    config = snapshot.config
    config['wheel_momentum_limits_nms'] = [10., 20., 20., 20.]
    config['soap_payload']['simulation']['output_step'] = 3.
    config['soap_payload']['control_systems']['reaction_wheels']['parameters'][0].update(
        inertia=[1., 1., 1.], initial_speed=[6., 0., 0., 0.])
    config['resources']['battery'].update(initial_charge_ah=60., reserve_ah=10.)
    config['resources']['storage'].update(capacity_bytes=[100., 100.], initial_used_bytes=[20., 0.])
    config['resources'].update(initial_propellant_kg=3., propellant_reserve_kg=1.)
    actions = [Action(name=name, goal_id=name, target_id='', kind=kind, start_s=start, duration_s=duration, parameters=parameters)
               for name, kind, start, duration, parameters in (
        ('turn', 'slew', 0., 1., {'soap': {'kind': 'slew'}, 'transition_to': 'cal'}), ('cal', 'calibration', 1., 1., {}),
        ('observe', 'point', 2., 2., {'produces_observations': True}), ('link', 'downlink', 2., 1., {}),
        ('wait', 'attitude_hold', 4., 2., {'generated_idle_hold': True}))]
    plan = ScheduleCandidate(name='fixture', snapshot=snapshot, goals=source.goals, actions=actions)
    rows = [dict(start_s=0., time_s=3., battery_charge_ah=59., storage_used_bytes=[35., 10.],
                 memory_free_bytes=155., sent_bytes=[10., 0.], generated_bytes=40., recorded_bytes=35., propellant_kg=2.5),
            dict(start_s=3., time_s=6., battery_charge_ah=58., storage_used_bytes=[50., 15.],
                 memory_free_bytes=135., sent_bytes=[20., 0.], generated_bytes=50., recorded_bytes=40., propellant_kg=2.)]
    return TwinRunResult(name='execution', schedule=plan, success=True, executed_actions=[a.clone() for a in actions],
                        telemetry=[{'table': 'telemetry', 'time_s': time, 'rw_1': h, 'rw_2': 1., 'rw_3': 2., 'rw_4': 3.}
                                   for time, h in ((3., 1.), (6., 4.))], telemetry_units=telemetry_units(4, {}),
                        feedback=DynamicConstraintFeedback(name='trace', resource_profiles=rows))


def test_unknown_instrument_exports_scalar_with_unit_without_core_branch_and_roundtrips():
    twin = execution()
    twin.schedule.snapshot.domain = 'laboratory_instrument'
    twin.metrics, twin.metric_units = {'integrated_current': 2.}, {'integrated_current': 'A h'}
    twin.schedule.snapshot.config['objectives'] = [dict(name='charge', source='execution', metric='integrated_current', direction='max', unit='C')]
    assert objective_values(twin.schedule, NS(), twin) == {'charge': 7200.}
    project = MissionProject(name='metrics')
    project.add_item(twin)
    restored = MissionProject.from_dict(project.to_dict()).get_item(twin.name)
    assert restored.metrics == twin.metrics and restored.metric_units == twin.metric_units
    twin.metric_units = {}
    with pytest.raises(PlannerError, match='UNIT_MISSING'):
        objective_values(twin.schedule, NS(), twin)
    twin.metrics = {}
    with pytest.raises(PlannerError, match='OBJECTIVE_UNAVAILABLE'):
        objective_values(twin.schedule, NS(), twin)


def test_spacecraft_summary_counts_time_union_bytes_initial_wheels_and_explicit_scales():
    twin = execution()
    twin.schedule.snapshot.config['resource_margin_normalization'] = {
        'minimum_battery_reserve_margin_ah': {'value': 96.*3600., 'unit': 'C'},
        'minimum_memory_free_bytes': {'value': 270., 'unit': 'byte'},
        'minimum_wheel_1_margin_nms': {'value': 8., 'unit': 'N m s'},
        'minimum_propellant_reserve_margin_kg': {'value': 10., 'unit': 'kg'},
    }
    original = deepcopy(twin.to_dict())
    result = summarize(twin)
    values = result['metrics']
    expected = dict(total_slew_time_s=1., dump_count=0., fuel_used_kg=1., idle_time_s=2.,
        calibration_time_s=1., calibration_transition_time_s=1., calibration_overhead_s=2.,
        generated_bytes=90., recorded_bytes=75., downlinked_bytes=30., downlinked_generated_fraction=1/3,
        terminal_memory_bytes=65., minimum_battery_charge_ah=58., minimum_battery_reserve_margin_ah=48.,
        minimum_memory_free_bytes=135., maximum_wheel_momentum_fraction=.6,
        minimum_wheel_1_margin_nms=4., minimum_propellant_reserve_margin_kg=1., minimum_normalized_resource_margin=.1)
    assert {key: values[key] for key in expected} == pytest.approx(expected)
    assert twin.to_dict() == original
    twin.metrics, twin.metric_units = values, result['metric_units']
    twin.schedule.snapshot.config['objectives'] = [dict(name='time', source='execution', metric='total_slew_time_s', direction='min', unit='min')]
    assert objective_values(twin.schedule, NS(), twin) == {'time': 1/60}


@pytest.mark.parametrize('failure', ['failed', 'resource_gap', 'wheel_gap', 'wheel_duplicate', 'missing_counter'])
def test_incomplete_data_never_produce_a_cheap_plan(failure):
    twin = execution()
    if failure == 'failed': twin.success = False
    elif failure == 'resource_gap': twin.feedback.resource_profiles[1]['start_s'] = 4.
    elif failure == 'wheel_gap': twin.telemetry.pop(0)
    elif failure == 'wheel_duplicate': twin.telemetry.insert(0, dict(twin.telemetry[0]))
    else: del twin.feedback.resource_profiles[0]['generated_bytes']
    values = summarize(twin)['metrics']
    if failure == 'failed':
        counters = {'missed_locked_goals', 'missed_critical_goals', 'missed_locked_critical_goals'}
        assert all(value is None for key, value in values.items() if key not in counters)
        assert {key: values[key] for key in counters} == dict.fromkeys(counters, 0)
    elif failure == 'resource_gap': assert values['minimum_battery_charge_ah'] is None
    elif failure in {'wheel_gap', 'wheel_duplicate'}: assert values['maximum_wheel_momentum_fraction'] is None
    else:
        assert values['generated_bytes'] is None and values['downlinked_generated_fraction'] is None
        assert values['recorded_bytes'] == 75.


@pytest.mark.parametrize('spec', [{}, {'unknown': {'value': 1., 'unit': '1'}},
    {'minimum_memory_free_bytes': {'value': 0., 'unit': 'byte'}},
    {'minimum_memory_free_bytes': {'value': 1., 'unit': 'J'}},
    {'minimum_memory_free_bytes': {'value': True, 'unit': 'byte'}}])
def test_normalization_requires_explicit_valid_physical_scales(spec):
    twin = execution()
    twin.schedule.snapshot.config['resource_margin_normalization'] = spec
    with pytest.raises(PlannerError, match='0655_MARGIN_NORMALIZATION_INVALID|1607_UNIT_INCOMPATIBLE|0669_METRIC_VALUE_INVALID'):
        normalization(twin.schedule.snapshot)


def test_no_default_scales_or_clipping_of_data_ratio():
    twin = execution()
    assert summarize(twin)['metrics']['minimum_normalized_resource_margin'] is None
    for row in twin.feedback.resource_profiles:
        row['generated_bytes'] = 1.
    assert summarize(twin)['metrics']['downlinked_generated_fraction'] == 15.
    for row in twin.feedback.resource_profiles:
        row['generated_bytes'] = 0.
    assert summarize(twin)['metrics']['downlinked_generated_fraction'] is None


def test_resource_counters_distinguish_generation_from_recording_after_ssd_failure():
    from tests.planner.spacecraft.test_spacecraft_data_failures import recording
    from tests.planner.spacecraft.test_spacecraft_data_failures import fault
    from tests.planner.spacecraft.test_spacecraft_resource_contracts import schedule
    from planner.plugins.twin.spacecraft.faults.failures import apply_failures
    from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
    plan = schedule()
    plan.actions = [recording('data', 0., 6.)]
    apply_failures(plan, [fault(at=3., group_indices=[0])])
    _, trace, _ = spacecraft_resource_trace(plan)
    assert sum(row['generated_bytes'] for row in trace) == 12.
    assert sum(row['recorded_bytes'] for row in trace) == 6.


def test_invalid_normalization_is_rejected_before_native_start():
    from tests.planner.spacecraft.test_spacecraft_thermal_contract import plan
    from tests.planner.spacecraft.test_spacecraft_thermal_contract import NoNative
    from planner.plugins.scheduler.checker import check_schedule
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    candidate = plan()
    candidate.snapshot.config['resource_margin_normalization'] = {
        'minimum_memory_free_bytes': {'value': -1., 'unit': 'byte'}}
    with pytest.raises(PlannerError, match='MARGIN_NORMALIZATION_INVALID'):
        SoapTwin(simulator=NoNative()).simulate_nominal(check_schedule(candidate))
