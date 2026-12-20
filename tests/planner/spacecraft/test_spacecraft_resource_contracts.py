"""Короткие балансы КА: до 6 секунд, без SOAP, каталога миссии и нагрузочных запусков."""

from copy import deepcopy
from itertools import islice

import pytest

from planner.domain import Action, EngineProfile, Goals, ScenarioSnapshot, ScheduleCandidate
from planner.errors import PlannerError
from planner.physics.spacecraft.solar import solar_array_power
from planner.plugins.twin.spacecraft.equipment.hardware import profile_edges
from planner.plugins.twin.spacecraft.spacecraft_resources import FormatterComponentPowerModel
from planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
from planner.plugins.twin.spacecraft.spacecraft_resources import resource_intervals
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from tests.fixtures.power_inputs import reference_solar_array
from tests.fixtures.spacecraft import demo_resources


def schedule():
    resources = demo_resources(6.)
    del resources["solar_array"]
    resources["solar_generation_w"] = [{"start_s": 0., "end_s": 6., "value": 2000.}]
    resources.pop("thermal")
    resources["battery"].update(charge_efficiency=1., discharge_efficiency=1.)
    resources["integration_step_s"] = 2.
    resources["base_power_w"][0]["value"] = 280.
    resources["formatter"]["idle_power_w"] = 0.
    return ScheduleCandidate(name="resource-contract", goals=Goals(name="empty"), scenario=ScenarioSnapshot(
        name="spacecraft", scenario="spacecraft", sandbox=True,
        epoch_utc="2026-01-01T00:00:00Z", horizon_s=6., time_quantum_s=1.,
        profile=EngineProfile(name="unused"), config={"resources": resources, "soap_payload": {}}))


@pytest.mark.parametrize('available,band', [
    (False, 'GP2'), (False, 'GP3'), (False, 'GP4'), (False, 'GP5'),
    (True, 'GP2'), (True, 'GP4'),
])
def test_cryo_state_controls_only_the_declared_receiver_groups(available, band):
    """Явный запрет GP4/GP5 проверяется на одном шестисекундном интервале."""
    plan = schedule()
    plan.scenario.scenario = 'svlbi'
    plan.scenario.config['resources']['cryocooler_available'] = available
    plan.actions = [Action(name='receiver', goal_id='receiver', kind='science_scan',
        target_id='fixture', start_s=0., duration_s=6., parameters={'bands': [band]})]
    violations, trace, _ = spacecraft_resource_trace(plan)
    expected = {'0238_CRYO_UNAVAILABLE'} if not available and band in {'GP4', 'GP5'} else set()
    assert {v.code for v in violations} == expected
    assert all(row['cryocooler_available'] is available for row in trace)
    for violation in violations:
        assert violation.activity_ids == ['receiver']
        assert violation.observed == [band] and violation.limit == ['GP2', 'GP3']


@pytest.mark.parametrize('value', ['false', 0, 1, None, [], 'missing'])
def test_ambiguous_cryo_state_is_rejected_by_resources_and_before_native(value):
    """JSON-строки/числа не становятся true; не запускаются ни SOAP, ни интегратор."""
    from tests.planner.spacecraft.test_spacecraft_thermal_contract import plan as checked_fixture
    from planner.plugins.scheduler.checker import check_schedule
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    candidate = checked_fixture()
    if value == 'missing':
        candidate.scenario.config['resources'].pop('cryocooler_available')
    else:
        candidate.scenario.config['resources']['cryocooler_available'] = value
    candidate = check_schedule(candidate)
    original = candidate.to_dict()
    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail('Неверный флаг 4-K контура должен быть отвергнут до SOAP')
    twin = SoapTwin(simulator=NoNative())
    for run in (spacecraft_resource_trace, twin.simulate_nominal):
        with pytest.raises(PlannerError, match='PHYSICAL_INPUT_INVALID') as error:
            run(candidate)
        assert error.value.details['field'] == 'resources.cryocooler_available'
    assert candidate.to_dict() == original and twin.last_native_result is None


@pytest.mark.parametrize('mode, failed, expected_rate', [
    ('independent', (), 1.2e9), ('duplicate', (), .6e9),
    ('duplicate', ('transmission-a',), .6e9), ('duplicate', ('transmission-b',), .6e9),
    ('duplicate', ('transmission-a', 'transmission-b'), 0.),
])
def test_two_brtk_actions_count_unique_data_and_sum_both_power_loads(mode, failed, expected_rate):
    from planner.plugins.scheduler.spacecraft.program.downlink import paired_downlinks
    plan = schedule()
    goals = paired_downlinks('transmission', start_s=0., end_s=6., ground_links=[{}, {}],
        group_fractions=[1., 0., 0., 0., 0., 0., 0.], additional_power_w=[2., 3.], bus_resource='bus', data_mode=mode)
    plan.goals = goals
    plan.actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
        start_s=0., duration_s=g.duration_s, resources=g.resources, parameters=g.parameters) for g in goals.get_items()]
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 2e9
    errors, trace, final = spacecraft_resource_trace(plan, failed_downlinks=set(failed))
    assert not errors
    assert final['storage_used_bytes'][0] == pytest.approx(2e9 - expected_rate / 8 * 6)
    assert all(row['load_w'] == 285. for row in trace)
    assert final['battery_charge_ah'] == pytest.approx(60 + (2000 - 285) * 6 / (28 * 3600))
    assert {g.kind for g in goals.get_items()} == {'downlink_a', 'downlink_b'}


def test_duplicate_stream_cannot_silently_change_clock_or_ssd_routing():
    from planner.plugins.twin.spacecraft.radio.downlink import duplicate_groups
    actions = [Action(name=str(i), goal_id=str(i), target_id='', kind='downlink', start_s=0., duration_s=2.,
        parameters={'data_mode': 'duplicate', 'data_stream_id': 'packet-set', 'channel_rates_bps': [600e6],
                    'group_fractions': [1., 0.]}) for i in range(2)]
    assert len(duplicate_groups(actions, placed=True)['packet-set']) == 2
    actions[1].start_s = 1.
    with pytest.raises(PlannerError, match='DOWNLINK_STREAM_INVALID'):
        duplicate_groups(actions, placed=True)
    actions[1].start_s = 0.
    actions[1].parameters['group_fractions'] = [0., 1.]
    with pytest.raises(PlannerError, match='DOWNLINK_STREAM_INVALID'):
        duplicate_groups(actions, placed=True)


def test_resource_prefix_does_not_change_auxiliary_duration_or_integrate_future():
    from planner.plugins.scheduler.spacecraft.program.downlink import paired_downlinks
    plan = schedule()
    goal = paired_downlinks('long-link', start_s=0., end_s=6., ground_links=[{}, {}],
        group_fractions=[1., 0., 0., 0., 0., 0., 0.], additional_power_w=[0., 0.], bus_resource='bus').get_items()[0]
    plan.actions = [Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id='', start_s=0.,
        duration_s=6., resources=goal.resources, parameters=goal.parameters)]
    plan.scenario.horizon_s = 2.
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 1e9
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors and max(row['time_s'] for row in trace) == 2.
    assert final['storage_used_bytes'][0] == pytest.approx(1e9 - 600e6 / 8 * 2)
    assert plan.actions[0].duration_s == 6.


def test_power_profile_and_array_have_identical_energy_balances():
    plan = schedule()
    baseline = spacecraft_resource_trace(plan)[1]
    config = plan.scenario.config["resources"]
    del config["solar_generation_w"]
    config["solar_array"] = {"area_m2": 2., "efficiency_bol": .5, "degradation_fraction": 0.,
        "bus_efficiency": 1., "solar_irradiance_w_m2": 2000., "illumination_model": "sun_tracking_unshadowed",
        "source": "synthetic", "flight_value_confirmed": False}
    _, trace, final = spacecraft_resource_trace(plan)
    for before, after in zip(baseline, trace, strict=True):
        assert before["solar_w"] == after["solar_w"] == 2000.
        assert before["battery_charge_ah"] == after["battery_charge_ah"]
    assert final["battery_charge_ah"] == pytest.approx(60 + (2000 - 280) * 6 / (28 * 3600))
    assert final["load_current_a"] == 10.
    assert final["solar_power_status"] == "derived" and final["solar_flight_value_confirmed"] is False
    config["solar_array"]["area_m2"] = 1.
    assert spacecraft_resource_trace(plan)[2]["solar_w"] == 1000.
    config["solar_array"]["degradation_fraction"] = .3
    assert spacecraft_resource_trace(plan)[2]["solar_w"] == 700.
    assert final["solar_w"] == 2000.  # Старый результат не изменяется.
    config["solar_generation_w"] = []
    with pytest.raises(PlannerError, match="SOLAR_INPUT_INVALID"):
        spacecraft_resource_trace(plan)


def test_heritage_coefficients_keep_provenance_and_eol_meaning():
    model = reference_solar_array(bus_efficiency=1.)
    assert model["solar_irradiance_w_m2"] == 1361.
    assert model["source"] == "navigator_heritage" and model["flight_value_confirmed"] is False
    parameters = {key: model[key] for key in ("area_m2", "efficiency_bol", "degradation_fraction", "bus_efficiency")}
    assert solar_array_power(1361., **parameters) == pytest.approx(2085.993812)
    assert solar_array_power(0., **parameters) == 0.
    assert solar_array_power(1361., **(parameters | {"degradation_fraction": 1.})) == 0.
    plan = schedule()
    config = plan.scenario.config["resources"]
    del config["solar_generation_w"]
    config["solar_array"] = model | {"flight_value_confirmed": True}
    with pytest.raises(PlannerError, match="SOLAR_INPUT_INVALID"):
        spacecraft_resource_trace(plan)


def test_default_panels_track_sun_without_eclipse_or_attitude_losses():
    plan = schedule()
    plan.scenario.config["resources"] = demo_resources(6.)
    for quaternion in ([1., 0., 0., 0.], [0., 1., 0., 0.], [0., 0., 1., 0.]):
        plan.scenario.config["soap_payload"]["spacecraft"] = {"quaternion": quaternion}
        _, trace, _ = spacecraft_resource_trace(plan)
        assert all(row["solar_w"] == pytest.approx(2085.993812) for row in trace)
        assert all(row["solar_illumination_model"] == "sun_tracking_unshadowed" for row in trace)
    plan.scenario.config["resources"]["solar_array"]["illumination_model"] = "unknown"
    with pytest.raises(PlannerError, match="SOLAR_INPUT_INVALID"):
        spacecraft_resource_trace(plan)


@pytest.mark.parametrize("field,value", [("area_m2", 0.), ("efficiency_bol", 1.1),
    ("degradation_fraction", -.1), ("bus_efficiency", float("nan")), ("area_m2", True)])
def test_solar_invalid_inputs_are_rejected(field, value):
    parameters = dict(area_m2=1., efficiency_bol=.3, degradation_fraction=.3, bus_efficiency=1.)
    with pytest.raises(PlannerError, match="SOLAR_INPUT_INVALID"):
        solar_array_power(1361., **(parameters | {field: value}))


def test_interval_generator_yields_only_requested_prefix_and_keeps_events():
    # Проверяется ленивый протокол: 4 пары, а не расчёт указанного горизонта.
    assert list(islice(resource_intervals(1e12, 1., [1.5]), 4)) == [(0., 1.), (1., 1.5), (1.5, 2.), (2., 3.)]
    assert list(resource_intervals(6., 2., [1., 1., 5., -1., 10.])) == [(0., 1.), (1., 2.), (2., 4.), (4., 5.), (5., 6.)]


def test_explicit_bus_power_profile_and_receiver_load_use_actual_boundaries():
    plan = schedule()
    config = plan.scenario.config["resources"]
    config["solar_generation_w"] = [{"start_s": 0., "end_s": 1., "value": 2000.},
                                     {"start_s": 1., "end_s": 6., "value": 0.}]
    plan.actions = [Action(name="observation", goal_id="observation", kind="point", target_id="source", start_s=1., duration_s=3.,
                           parameters={"bands": ["GP2"], "additional_power_w": 20.})]
    violations, trace, final = spacecraft_resource_trace(plan)
    assert not violations
    assert [row["time_s"] for row in trace] == [1., 2., 4., 6.]
    assert [row["load_w"] for row in trace] == [280., 940., 940., 280.]
    # Интеграл: генерация 2000 J, база 1680 J, приёмник+добавочная нагрузка 1980 J.
    assert final["battery_charge_ah"] == pytest.approx(60 + (2000 - 1680 - 1980) / (28 * 3600))
    assert trace[1]["active_bands"] == ["GP2"] and trace[1]["active_targets"] == ["source"]
    assert trace[1]["cryocooler_available"] is True
    assert final["active_bands"] == []


@pytest.mark.parametrize("mode,failed,expected_used,expected_sent", [
    ("duplicate", False, 11., 6.), ("independent", False, 5., 12.), ("independent", True, 17., 0.),
])
def test_storage_counts_unique_data_and_reports_downlink_state(mode, failed, expected_used, expected_sent):
    plan = schedule()
    config = plan.scenario.config["resources"]
    assert sum(config["storage"]["capacity_bytes"]) == 369.6e12
    config["storage"]["initial_used_bytes"][0] = 5.
    routing = [1., 0., 0., 0., 0., 0., 0.]
    plan.actions = [
        Action(name="record", goal_id="record", kind="point", target_id="source", start_s=0., duration_s=6.,
               parameters={"bands": ["GP2"], "recording_streams": [{"sample_rate_hz": 8., "bits_per_sample": 2,
                    "streams": 1, "representation": "real", "group_fractions": routing}]}),
        Action(name="send", goal_id="send", kind="downlink", target_id="ground", start_s=0., duration_s=6.,
               parameters={"channel_rates_bps": [8., 8.], "data_mode": mode, "group_fractions": routing}),
    ]
    errors, trace, final = spacecraft_resource_trace(plan, failed_downlinks=["send"] if failed else [])
    assert not errors
    assert final["storage_used_bytes"] == [expected_used, 0., 0., 0., 0., 0., 0.]
    assert sum(sum(row["sent_bytes"]) for row in trace) == expected_sent
    state = final['downlink_states'][0]
    assert {key: state[key] for key in ('action_id', 'status', 'data_mode')} == {
        'action_id': 'send', 'status': 'unavailable' if failed else 'active', 'data_mode': mode}
    assert len(state['channels']) == 2
    assert all(channel['channel_id'] is None and channel['status'] == state['status'] for channel in state['channels'])
    assert final['downlink_a_bytes'] == final['downlink_b_bytes'] == (0. if failed else None)


@pytest.mark.parametrize("profile", [
    [{"start_s": 0., "end_s": 6., "value": float("nan")}],
    [{"start_s": 0., "end_s": 2., "value": 1.}, {"start_s": 3., "end_s": 6., "value": 1.}],
    [{"start_s": 0., "end_s": 4., "value": 1.}, {"start_s": 3., "end_s": 6., "value": 1.}],
    [{"start_s": 0., "end_s": float("inf"), "value": 1.}],
])
def test_profile_errors_cannot_be_hidden_between_samples(profile):
    plan = schedule()
    plan.scenario.config["resources"]["solar_generation_w"] = profile
    with pytest.raises(PlannerError, match="PHYSICAL_INPUT"):
        spacecraft_resource_trace(plan)


@pytest.mark.parametrize("kind", ["spacecraft", "svlbi"])
def test_battery_limit_belongs_to_both_spacecraft_scenarios(kind):
    plan = schedule()
    plan.scenario.scenario = kind
    plan.scenario.config["resources"]["battery"]["capacity_ah"] = 71.
    with pytest.raises(PlannerError, match="BATTERY_INVALID"):
        spacecraft_resource_trace(plan)


def test_battery_charge_and_reserve_crossing_between_samples():
    plan = schedule()
    config = plan.scenario.config['resources']
    config['solar_generation_w'][0]['value'] = 0.
    # При 280 Вт и 28 В ток равен 10 А. Через 3 с заряд достигнет резерва.
    config['battery']['initial_charge_ah'] = 20. + 30. / 3600.
    violations, trace, final = spacecraft_resource_trace(plan)
    assert [row['time_s'] for row in trace] == [2., 4., 6.]
    assert [row['battery_charge_ah'] for row in trace] == pytest.approx(
        [20. + 10. * (3. - t) / 3600. for t in (2., 4., 6.)], abs=1e-12)
    assert final['battery_charge_ah'] == trace[-1]['battery_charge_ah']
    assert [v.code for v in violations] == ['0118_BATTERY_RESERVE'] * 2
    assert violations[0].time_range == pytest.approx([3., 4.], abs=1e-10)
    assert violations[1].time_range == [4., 6.]


def test_component_inventory_is_explicit_and_aggregate_table_is_preserved():
    model = FormatterComponentPowerModel({"component_counts_by_mode": {"GP2+GP3": {"SSD": 2, "ADC": 1}},
        "component_unit_power_w": {"SSD": 11., "ADC": 5.}, "authoritative_mode_power_w": {"GP2+GP4+GP5": 3000.}})
    assert model.power(["GP2", "GP3"]) == {"power_w": 27., "status": "derived", "source": "component_inventory"}
    assert model.power(["GP2", "GP4", "GP5"])["power_w"] == 3000.
    for value in (float("nan"), -1., True):
        bad = deepcopy(model.configuration)
        bad["authoritative_mode_power_w"]["GP2+GP4+GP5"] = value
        with pytest.raises(PlannerError, match="PHYSICAL_INPUT_INVALID"):
            FormatterComponentPowerModel(bad).power(["GP2", "GP4", "GP5"])
    model.configuration["component_counts_by_mode"]["GP2+GP3"]["ADC"] = .5
    with pytest.raises(PlannerError, match="PHYSICAL_INPUT_INVALID"):
        model.power(["GP2", "GP3"])


@pytest.mark.parametrize("change", [{"streams": 1.5}, {"streams": True}, {"sample_rate_hz": float("nan")},
    {"group_fractions": [float("inf"), 0.]}, {"group_fractions": [.5, .5000001]}])
def test_recording_rejects_fractional_devices_and_nonfinite_inputs(change):
    stream = {"sample_rate_hz": 4e9, "bits_per_sample": 2, "streams": 2,
              "representation": "real", "group_fractions": [.5, .5]}
    with pytest.raises(PlannerError):
        recording_rates([stream | change], 2)


def test_l1_sensitivity_passes_area_and_eol_efficiency_to_resource_balance(tmp_path):
    """Четыре шестисекундных баланса; научная пропускная способность не имитируется."""
    from planner.domain import ExperimentIntent, PlanEvaluation
    from planner.plugins.outer.optimization.nsga import OuterOptimizer
    plan = schedule()
    config = plan.scenario.config
    del config["resources"]["solar_generation_w"]
    config["resources"]["solar_array"] = reference_solar_array(bus_efficiency=1.)
    config["objectives"] = [{"name": "charge", "metric": "battery_charge_ah", "source": "telemetry",
                             "reduction": "max", "direction": "max", "unit": "A h"}]
    intent = ExperimentIntent(name="sensitivity", scenario=plan.scenario, goals=plan.goals)
    before = intent.to_dict()
    cases = [{"changes": [
        {"path": ["resources", "solar_array", "area_m2"], "value": area},
        {"path": ["resources", "solar_array", "degradation_fraction"], "value": 1 - eol / .268}],
        "regressors": [area, eol]} for area in (7., 9.) for eol in (.17, .20)]

    def balance_only(candidate):
        variant = ScheduleCandidate(name="balance", scenario=candidate.scenario, goals=candidate.goals)
        errors, _, final = spacecraft_resource_trace(variant)
        return PlanEvaluation(name="resource-only", schedule=variant, feasible=not errors,
                              objectives={"charge": final["battery_charge_ah"]}, objective_units={"charge": "A h"})

    result = OuterOptimizer(version_provider=lambda: {"test": "resource-contract"}).sensitivity(
        intent, cases, balance_only, tmp_path)
    assert intent.to_dict() == before
    assert len({row["cache_key"] for row in result["records"]}) == 4
    for row in result["records"]:
        area, eol = row["parameters"]
        assert row["feasible"]
        assert row["objectives"]["charge"] == pytest.approx(60 + (1361 * area * eol - 280) * 6 / (28 * 3600))
    assert result["objective_units"] == {"charge": "A h"}
    assert result["regressions"]["charge"]["identifiable"]


@pytest.mark.parametrize('key', ['end_s', 'value'])
def test_unrepresentable_power_profile_number(key):
    row = {'start_s': 0, 'end_s': 6, 'value': 12}
    row[key] = 10**400
    with pytest.raises(PlannerError, match='PHYSICAL_INPUT_INVALID'):
        profile_edges([row], 6)


@pytest.mark.parametrize('group,key,value,accepted,form_accepts', [
    ('battery', 'capacity_ah', 0., False, False),
    ('battery', 'initial_charge_ah', 0., True, True),
    ('battery', 'bus_voltage_v', 0., False, False),
    ('battery', 'charge_efficiency', 1., True, True),
    ('battery', 'discharge_efficiency', 1.01, False, False),
    ('battery', 'critical_ah', False, False, False),
    ('thermal', 'initial_temperature_k', 0., False, True),
    ('thermal', 'min_temperature_k', 0., False, True),
    ('thermal', 'max_temperature_k', 0., False, True),
    ('thermal', 'sink_temperature_k', 0., True, True),
    ('thermal', 'external_heat_w', -1., True, False),
    ('thermal', 'radiator_area_m2', 0., True, False),
    ('thermal', 'emissivity', 1., True, True),
    ('thermal', 'electrical_heat_fraction', -0.01, False, False),
])
def test_model_and_authoring_form_check_field_boundary(group, key, value, accepted, form_accepts):
    from jsonschema import Draft202012Validator
    from planner.plugins.experiment.spacecraft.forms.resources import resource_fields
    from planner.plugins.twin.spacecraft.equipment.battery import validate_battery
    from planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal

    scenario = schedule().scenario
    scenario.config['resources'] = demo_resources(6.)
    section = scenario.config['resources'][group]
    section[key] = value
    snapshot = deepcopy(section)
    validate, code = ((validate_battery, 'BATTERY_INVALID') if group == 'battery'
                      else (validate_thermal, 'THERMAL_INPUT_INVALID'))
    if accepted:
        assert validate(scenario) == section
    else:
        with pytest.raises(PlannerError, match=code):
            validate(scenario)
    assert section == snapshot
    schema = resource_fields()['properties'][group]
    assert Draft202012Validator(schema).is_valid(section) == form_accepts
