"""Реестр §11: один аналитический scan, три задержки; без GDS/нагрузки/миссий."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from planner.domain import Action, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.twin.antenna.antenna_failures import SCHEMA
from planner.plugins.twin.antenna.antenna_failures import TWIN_FAILURES
from planner.plugins.twin.antenna.antenna_failures import OBSERVATION_FAILURES
from planner.plugins.twin.antenna.antenna_failures import apply_failures
from planner.plugins.twin.antenna.antenna_failures import compile_failures
from planner.plugins.twin.antenna.antenna_failures import failure_catalogue
from planner.plugins.twin.antenna.antenna_failures import validate_named_failures
from planner.plugins.science.antenna.antenna_masks import failed_scan_mask
from planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.twin.antenna.antennaarray import AntennaTwin
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.uncertainty import assess_ensemble, exposure_seconds, fault_variant, _validate_configuration
from tests.fixtures.antenna import demo_intent


def fixture(monkeypatch=None, *, science=False):
    """Настоящие три baseline; при запросе механика имеет аналитический az/el."""
    intent = demo_intent(scan_count=1)
    if science:
        from tests.fixtures.ariadna_cases import scientific_intent
        intent = scientific_intent()
    else:
        intent.snapshot.profile.observation, intent.snapshot.profile.science = 'eop', 'fisher'
        intent.snapshot.config['science'] = {'delay_sigma_ps': 20.}
        for station in intent.snapshot.config['stations']:
            station['clock_noise'] = {'random_walk_s2_per_s': 1e-26, 'integrated_walk_s2_per_s3': 1e-33}
            station['wet_turbulence'] = {'cn_m_minus_one_third': 1e-7}
    goal = intent.goals.get_items()[0]
    action = Action(name='actual-scan', goal_id=goal.name, kind='science_scan', target_id=goal.target_id,
                    resources=goal.resources, start_s=60., duration_s=25.)
    plan = ScheduleCandidate(name='small', snapshot=intent.snapshot, goals=intent.goals, actions=[action])
    if monkeypatch is not None:
        from planner.physics.antenna import antenna
        import planner.plugins.twin.antenna.antennaarray as twin
        monkeypatch.setattr(antenna, 'az_el', lambda s, p, e, t, x: (4.+.1*t, 45.+.01*t))
        monkeypatch.setattr(twin, 'visibility', lambda *args, **kwargs: {'visible': True, 'elevation_margin_deg': 20.})
        plan = check_schedule(plan, dynamics=True)
        assert plan.status == 'FEASIBLE'
    engines = {'twin': AntennaTwin(), 'observation': EopObservationEngine(), 'science': FisherScienceEngine()}
    from planner.plugins.builtin import application_plugin
    return plan, SimpleNamespace(resolve=lambda kind, snapshot: engines[kind],
                                 application_plugins=lambda: (application_plugin(),))


def interval(kind='station_outage', **kwargs):
    return {'type': kind, 'station_ids': ['synthetic-0'], 'at_utc': '2026-10-09T00:00:10Z',
            'end_utc': '2026-10-09T00:00:20Z', **kwargs}


def assessment(failures):
    return {'seed': 53, 'samples_per_stratum': 1,
            'fault_strata': [{'name': 'specified', 'probability': 1., 'failures': failures}]}


def test_complete_registry_matches_explicit_engine_capabilities_and_unmodeled_transport():
    plan, registry = fixture()
    catalogue = failure_catalogue()
    assert catalogue['schema'] == SCHEMA and len(catalogue['models']) == 10
    assert set(registry.resolve('twin', plan.snapshot).spec.capabilities['fault_models']) == set(TWIN_FAILURES)
    assert set(registry.resolve('observation', plan.snapshot).spec.capabilities['fault_models']) == set(OBSERVATION_FAILURES)
    assert catalogue['models'][-1]['status'] == 'not_modeled'
    with pytest.raises(PlannerError, match='FAULT_MODEL_NOT_AVAILABLE'):
        compile_failures(plan.snapshot, [{'type': 'data_link_outage'}], registry=registry)


@pytest.mark.parametrize('kind', ['station_outage', 'weather_station_outage', 'maintenance_window'])
def test_observation_outages_preserve_drive_and_append_intervals(kind):
    plan, registry = fixture()
    before = deepcopy(plan.to_dict())
    variant = plan.clone()
    faults = [interval(kind), interval(kind, at_utc='2026-10-09T00:00:30Z', end_utc='2026-10-09T00:00:40Z')]
    compile_failures(plan.snapshot, faults, registry=registry)
    apply_failures(variant, faults)
    station = variant.snapshot.config['stations'][0]
    assert station['observation_unavailable'] == [[10., 20.], [30., 40.]]
    for field in ['available', 'initial_state', 'max_az_speed_deg_s', 'az_acceleration_deg_s2']:
        assert station.get(field) == plan.snapshot.config['stations'][0].get(field)
    assert plan.to_dict() == before


@pytest.mark.parametrize('failure,path,value', [
    ({'type':'station_degraded_slew','station_id':'synthetic-0','max_az_speed_deg_s':5.}, ['stations',0,'max_az_speed_deg_s'], 5.),
    ({'type':'clock_degradation','station_id':'synthetic-0','random_walk_s2_per_s':1e-20}, ['stations',0,'clock_noise','random_walk_s2_per_s'], 1e-20),
    ({'type':'atmosphere_bad','station_id':'synthetic-0','cn_m_minus_one_third':2e-7}, ['stations',0,'wet_turbulence','cn_m_minus_one_third'], 2e-7),
    ({'type':'rfi_degradation','delay_sigma_ps':40.}, ['science','delay_sigma_ps'], 40.),
])
def test_degradation_uses_explicit_existing_physical_input(failure, path, value):
    plan, registry = fixture()
    assert compile_failures(plan.snapshot, [failure], registry=registry) == [('set', path, value)]
    variant = plan.clone(); apply_failures(variant, [failure])
    actual = variant.snapshot.config
    for key in path: actual = actual[key]
    assert actual == value
    config = assessment([failure]); config['fault_strata'][0]['changes'] = [{'path': path, 'value': value}]
    with pytest.raises(PlannerError, match='FAULT_PARAMETER_CONFLICT'):
        validate_named_failures(plan.snapshot, registry, config, schedule=plan)


def test_source_and_scan_selectors_are_resolved_in_actual_plan():
    plan, registry = fixture()
    source = {'type':'source_unavailable','source_ids':[plan.actions[0].target_id],
              'at_utc':'2026-10-09T00:00:10Z','end_utc':'2026-10-09T00:00:20Z'}
    faults = [source, {'type':'scan_failure','goal_ids':[plan.actions[0].goal_id]}]
    compile_failures(plan.snapshot, faults, registry=registry)
    variant = plan.clone(); apply_failures(variant, faults)
    assert variant.snapshot.config['sources'][0]['observation_unavailable'] == [[10.,20.]]
    assert failed_scan_mask(variant) == {'actual-scan':'scan_failure'}
    with pytest.raises(PlannerError, match='ANTENNA_FAULT_INVALID'):
        compile_failures(plan.snapshot, [{'type':'scan_failure','scan_ids':['typo']}], schedule=plan)
    variant = plan.clone(); variant.snapshot.config['past_until_s'] = 70.
    with pytest.raises(PlannerError, match='ANTENNA_FAULT_INVALID'):
        compile_failures(variant.snapshot, [{'type':'scan_failure','scan_ids':['actual-scan']}], schedule=variant)


@pytest.mark.parametrize('failure', [
    {'type':'unknown'}, interval(station_ids=['typo']), interval(extra=1),
    interval(end_utc='2026-10-09T00:00:09Z'),
    {'type':'scan_failure','scan_ids':['actual-scan'],'goal_ids':['scan-0']},
    {'type':'scan_failure','goal_ids':[]},
    {'type':'station_degraded_slew','station_id':'synthetic-0','max_az_speed_deg_s':20.},
    {'type':'station_degraded_slew','station_id':'synthetic-0','max_az_speed_deg_s':True},
    {'type':'rfi_degradation','delay_sigma_ps':1.},
    {'type':'rfi_degradation','bandwidth_hz':1e9},
    {'type':'clock_degradation','station_id':'synthetic-0','random_walk_s2_per_s':-1.},
    {'type':'atmosphere_bad','station_id':'synthetic-0','cn_m_minus_one_third':float('inf')},
])
def test_bad_faults_fail_before_expensive_evaluation(failure):
    plan, registry = fixture()
    with pytest.raises(PlannerError, match='0056_ANTENNA_FAULT_INVALID'): compile_failures(plan.snapshot, [failure], registry=registry)


def test_preflight_scope_engine_support_duplicates_and_stratum_typos():
    from planner.runtime.fidelity import validate_assessment
    plan, registry = fixture()
    validate_assessment(plan.snapshot, registry, {'configuration': assessment([interval()])})
    plan.snapshot.domain = 'svlbi'
    with pytest.raises(PlannerError, match='ENGINE_DOMAIN_MISMATCH'):
        validate_assessment(plan.snapshot, registry, {'configuration': assessment([interval()])})
    plan.snapshot.domain = 'antennaarray'
    registry.resolve('twin', plan.snapshot).spec.capabilities['fault_models'] = []
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_MISSING'):
        validate_assessment(plan.snapshot, registry, {'configuration': assessment([interval()])})
    duplicate = [{'type':'rfi_degradation','delay_sigma_ps':40.}]*2
    with pytest.raises(PlannerError, match='ANTENNA_FAULT_INVALID'):
        compile_failures(plan.snapshot, duplicate)
    bad = assessment([]); bad['fault_strata'][0]['failure'] = interval()
    with pytest.raises(PlannerError, match='FAULT_PROBABILITIES_INVALID'): _validate_configuration(bad)


def test_scan_failure_keeps_physical_state_but_has_no_science_or_false_idle(monkeypatch):
    plan, registry = fixture(monkeypatch, science=True)
    twin, observation = registry.resolve('twin', plan.snapshot), registry.resolve('observation', plan.snapshot)
    nominal = twin.simulate_nominal(plan)
    data = observation.generate(nominal, seed=53)
    assert len(data.records) == 3
    faults = [{'type':'scan_failure','scan_ids':['actual-scan']}]
    closed = []
    monkeypatch.setattr(AntennaTwin, 'close', lambda instance: closed.append(instance), raising=False)
    variant = fault_variant(plan, [], failures=faults)
    assert len(closed) == 1 and closed[0] is not twin
    execution = twin.simulate_nominal(variant)
    assert execution.success and execution.final_state == nominal.final_state
    assert execution.telemetry == nominal.telemetry
    assert [a.name for a in execution.executed_actions] == ['actual-scan']
    import planner.plugins.science.astrometry.antennaarray as module
    monkeypatch.setattr(module, 'gaussian_sample', lambda *a, **k: pytest.fail('Masked scan must not allocate/sample covariance'))
    failed = observation.generate(execution, seed=53)
    assert not failed.records and failed.provenance['model_scope'] == data.provenance['model_scope']
    assert failed.provenance['observation_failures'] == [{'scan_id':'actual-scan','goal_id':plan.actions[0].goal_id,'reason':'scan_failure'}]
    science = registry.resolve('science', plan.snapshot).infer(failed)
    assert science.metrics['scans_total'] == science.metrics['physically_completed_scans'] == science.metrics['failed_scans'] == 1
    assert science.metrics['successful_scans'] == science.metrics['science_duty_cycle'] == 0
    assert science.metrics['idle_fraction'] == pytest.approx(data.arrays['speed_metrics']['idle_fraction'])
    report = assess_ensemble(plan, registry, assessment(faults))
    row = report['samples'][0]
    assert row['execution_success'] and row['observation_success'] is False and not row['success']
    assert row['loss_exposure_fraction'] == 1. and '1121_SCAN_OBSERVATION_FAILURE' in row['failure_modes']
    assert row['failures'] == faults and report['failure_model_registry']['schema'] == SCHEMA
    assert report['success_probability'] == 0.
    assert 'failed_scans' not in plan.snapshot.config['science']


def test_exposure_contract_accepts_completed_history_once(monkeypatch):
    from planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event
    plan, registry = fixture(monkeypatch)
    draft, receipt = prepare_antenna_event(plan, interval(at_utc='2026-10-09T00:01:40Z', end_utc='2026-10-09T00:02:00Z'))
    assert not draft.actions
    assert exposure_seconds(draft, registry.resolve('observation', plan.snapshot)) == 25.


def test_explicit_station_removal_uses_scan_interval_and_keeps_minimum_and_original(monkeypatch):
    plan, _ = fixture(monkeypatch)
    fourth = deepcopy(plan.snapshot.config['stations'][0]); fourth['station_id'] = 'fourth'
    plan.snapshot.config['stations'].append(fourth)
    plan.actions[0].resources.append('fourth')
    plan.goals.get(plan.actions[0].goal_id).resources.append('fourth')
    plan = check_schedule(plan, dynamics=True)
    before = plan.to_dict()
    during = interval(at_utc='2026-10-09T00:01:10Z', end_utc='2026-10-09T00:01:20Z')
    kept = fault_variant(plan, [], failures=[during])
    assert kept.actions[0].resources == plan.actions[0].resources
    removed = fault_variant(plan, [], failures=[during], remove_failed_stations=True)
    assert removed.status == 'FEASIBLE'
    assert removed.actions[0].resources == ['synthetic-1', 'synthetic-2', 'fourth']
    assert removed.goals.get(plan.actions[0].goal_id).resources == removed.actions[0].resources
    boundary = interval(at_utc='2026-10-09T00:00:40Z', end_utc='2026-10-09T00:01:00Z')
    assert len(fault_variant(plan, [], failures=[boundary], remove_failed_stations=True).actions[0].resources) == 4
    too_many = dict(during, station_ids=['synthetic-0', 'synthetic-1'])
    invalid = fault_variant(plan, [], failures=[too_many], remove_failed_stations=True)
    # Variant имеет лишь structural certificate: физический исход определяет L3.
    execution = AntennaTwin().simulate_nominal(invalid)
    assert not execution.success and any(v.code == '1318_STATION_COUNT' for v in execution.feedback.violations)
    assert plan.to_dict() == before
