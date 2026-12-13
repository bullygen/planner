"""Literal saved results for runtime/telemetry tests; no claimed physical execution."""

from planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, EngineSpec, Goals, PlanEvaluation, ScenarioSnapshot, ScheduleCandidate, ScienceEvaluation, TwinRunResult)
from planner.domain.plans import schedule_hash


def svlbi_evaluation():
    """Числа заданы буквально: тест экспорта не изображает научный эксперимент."""
    scenario = ScenarioSnapshot(name='fixture', scenario='svlbi', frame='ICRF',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=10., time_quantum_s=1., seed=17,
        profile=EngineProfile(name='fixture'), config={})
    action = Action(name='scan', goal_id='scan', target_id='q', kind='science_scan', start_s=0., duration_s=5.)
    schedule = ScheduleCandidate(name='plan', scenario=scenario, goals=Goals(name='goals'),
        actions=[action], status='FEASIBLE', diagnostics={'check_level': 'dynamics'},
        state_trace=[{'must_not_load': 'state'}])
    schedule.checked_hash = schedule_hash(schedule)
    twin = TwinRunResult(name='twin', schedule=schedule.clone(), success=True,
        executed_actions=[action.clone()], feedback=DynamicConstraintFeedback(name='feedback',
            resource_profiles=[{'must_not_load': 'resources'}]), telemetry=[{'must_not_load': 'telemetry'}],
        final_state={'t_s': 10., 'resources': {'battery_charge_ah': 7200., 'storage_used_bytes': [8., 16.],
                     'sent_bytes': [1., 2.], 'temperature_k': 4., 'thermal_status': 'model_fixture'}},
        telemetry_units={'battery_charge_ah': 'A s', 'storage_used_bytes': 'bit', 'temperature_k': 'K'},
        metrics={'downlinked_bytes': 800., 'minimum_battery_charge_ah': 3600., 'minimum_memory_free_bytes': 64.,
                 'maximum_wheel_momentum_fraction': .5, 'minimum_wheel_1_margin_nms': 2.},
        metric_units={'downlinked_bytes': 'bit', 'minimum_battery_charge_ah': 'A s',
                      'minimum_memory_free_bytes': 'byte', 'maximum_wheel_momentum_fraction': '1',
                      'minimum_wheel_1_margin_nms': 'N m s'},
        fidelity='literal_fixture', applicability=['Искусственные сохранённые числа'],
        provenance={'engine': EngineSpec(name='old-twin', kind='twin', plugin_id='soap', plugin_version='recorded-1', implementation_digest='a'*64),
                    'soap_result': {'must_not_load': 'native payload'}})
    science = ScienceEvaluation(name='science', metrics={'image_nrmse': .2}, metric_units={'image_nrmse': '1'},
        inference={'must_not_load': 'image'}, provenance={'schedule_hash': schedule.checked_hash},
        fidelity='literal_fixture')
    return PlanEvaluation(name='evaluation', schedule=schedule, feasible=True, twin=twin, science=science,
        objectives={'image_nrmse': .2, 'uv_quality': 0.}, objective_units={'image_nrmse': '1', 'uv_quality': '1'},
        objective_uncertainty={'image_nrmse': {'interval': [.1, .3]}})


def antenna_evaluation():
    scenario = ScenarioSnapshot(frame="ICRF", name='fixture', scenario='antennaarray', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=30., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='antenna'), seed=7,
        config={'science': {'parameter_scales': [1e-6, 2e-6, .001], 'sky_coverage': {'nside': 2, 'window_s': 30.}},
                'observation_unit': 'network_scan', 'target_observations_per_day': 1400})
    actions = [Action(name='a'+str(i), goal_id='g'+str(i), target_id='q'+str(i), kind='science_scan',
                       start_s=10.*i, duration_s=5., resources=['A', 'B', 'C']) for i in range(3)]
    schedule = ScheduleCandidate(name='plan', scenario=scenario, goals=Goals(name='goals'), actions=actions,
        status='FEASIBLE', repaired_decisions={'preferred_starts_s': {'g0': 0.}}, diagnostics={'check_level': 'dynamics'})
    schedule.checked_hash = schedule_hash(schedule)
    metrics = {'scans_total': 3, 'successful_scans': 2, 'successful_baseline_delays': 5,
        'observations_target_fraction': .4, 'mean_scan_duration_s': 5., 'mean_slew_time_s': 2.,
        'median_source_switch_interval_s': 10., 'p90_source_switch_interval_s': 10.,
        'idle_fraction': .5, 'science_duty_cycle': 1/3, 'mean_stations_per_scan': 3.,
        'minimum_stations_in_successful_scan': 3, 'celestial_occupied_pixel_fraction': 2/48,
        'fisher_logdet_scaled': -7., 'fisher_condition_number': 8., 'sigma_xp_rad': 180.,
        'sigma_yp_rad': 2e-6, 'sigma_ut1_s': .01}
    units = {key: '1' for key in metrics}
    units.update({key: 's' for key in metrics if key.endswith('_s')})
    units.update(sigma_xp_rad='deg', sigma_yp_rad='rad')
    science = ScienceEvaluation(name='science', metrics=metrics, metric_units=units,
        inference={'must_not_load': ['matrix']}, provenance={'model_scope': {'geometry': 'fixture'}},
        applicability=['Искусственные сохранённые числа, без физического расчёта'])
    twin = TwinRunResult(name='twin', schedule=schedule.clone(), success=True, executed_actions=[a.clone() for a in actions[:2]],
        final_state={'t_s': 30., 'omega': 1.}, feedback=DynamicConstraintFeedback(name='feedback'),
        telemetry=[{'must_not_load': 'telemetry'}])
    return PlanEvaluation(name='evaluation', schedule=schedule, feasible=True, science=science, twin=twin)


def spacecraft_evaluation():
    """Буквальные значения с разными единицами, смешанная наука не суммируется."""
    result = svlbi_evaluation()
    result.schedule.scenario.scenario = 'spacecraft'
    result.schedule.scenario.config = {'catalogue_ref': 'catalogue-version-3', 'sources': [{'source_id': 'q'}]}
    result.schedule.checked_hash = schedule_hash(result.schedule)
    result.twin.schedule = result.schedule.clone()
    result.twin.metrics.update(idle_time_s=2500., fuel_used_kg=500., minimum_propellant_reserve_margin_kg=4.)
    result.twin.metric_units.update(idle_time_s='ms', fuel_used_kg='g', minimum_propellant_reserve_margin_kg='kg')
    result.twin.final_state['resources']['propellant_kg'] = 24000.
    result.twin.telemetry_units['propellant_kg'] = 'g'
    result.science.provenance['schedule_hash'] = result.schedule.checked_hash
    result.science.metrics = {'scientific_value': 7.5, 'mandatory_completion_fraction': .5,
                             'too_completion_fraction': None, 'svlbi:session:image_nrmse': .2}
    result.science.metric_units = {key: '1' for key in result.science.metrics}
    result.science.fidelity = 'mixed_single_dish_and_visibility'
    result.objectives = {'configured_science': .42}
    result.objective_units = {'configured_science': '1'}
    return result

FAILURE_METRICS = [
    {"name": "delay", "metric": "duration", "direction": "min", "unit": "s"},
    {"name": "completion", "metric": "completion", "direction": "max", "unit": "1"},
]


def failure_snapshot(identity="fixture"):
    from planner.plugins.twin.failures.comparison import group, report

    rows = [
        dict(
            success=index == 0,
            execution_success=True,
            observation_success=index == 0,
            failure_modes=[] if index == 0 else ["DATA_LOSS", "DATA_LOSS"],
            science_degradation={
                "delay": {"reference": 10., "realized": 12. + index, "signed_loss": 2. + index},
                "completion": {"reference": 1., "realized": .5, "signed_loss": .5},
            },
        )
        for index in range(2)
    ]
    outage = group("nominal / outage", .25, rows, FAILURE_METRICS, interval=[.1, .9])
    return report(identity, "stratified_monte_carlo", FAILURE_METRICS, [outage])


def delivery(source, *, product='p', generated=2.0, received=4.0, size=20.0, initial=0.0, receiver='earth'):
    from planner.plugins.science.data_transport.delivery_metrics import delivery_dataset

    scene = ScenarioSnapshot(name=source, scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z', horizon_s=10.0, time_quantum_s=1.0, profile=EngineProfile(name='delivery', science='data_freshness'))
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': receiver, 'start_s': 0.0, 'end_s': 10.0, 'units': {'time': 's', 'volume': 'byte'}, 'receipt_history_complete': True, 'streams': [{'stream_id': 'images', 'initial_generated_at_s': initial, 'source_ref': 'initial:' + source}], 'products': [{'product_id': product, 'stream_id': 'images', 'generated_at_s': generated, 'size_bytes': size, 'deadline_s': 9.0, 'source_ref': 'acquisition:' + product}]}
    data = delivery_dataset(scene, context=context, receipts=[{'product_id': product, 'received_at_s': received, 'usable': True, 'source_ref': 'link:' + source}], schedule_hash='literal-schedule', source_ref=source, source_kind='synthetic')
    data.name = source
    return data


def merge(a, b, **options):
    from planner.plugins.experiment.data_transport.receiver_collection import combine_deliveries

    return combine_deliveries([('a', a), ('b', b)], receiver_id='earth', world_ref='literal-world', **options)
