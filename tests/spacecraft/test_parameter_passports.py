"""W01: реальные MSB/CAS и малые паспорта; без native, каталогов и обучения."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, EngineProfile, ExperimentIntent, Goals, ScenarioSnapshot
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import (
    FORMAT,
    ParameterRecord,
    ParameterRegistry,
    read_registry,
    registry_product,
    registry_schema,
)
from mission_planner.scenarios.spacecraft.navigator_profiles import PRESETS
from mission_planner.scenarios.spacecraft.navigator_profiles import navigator_registry
from mission_planner.scenarios.parameter_passports import attach_passport, capture_existing_registry
from mission_planner.storage.local_project_store import ProjectStore, digest


def record(**changes):
    """Буквальный лабораторный паспорт; его числа не являются характеристиками КА."""
    return {"parameter_id": "detector.power", "label": "Мощность лабораторного датчика", "quantity": "power",
            "unit": "W", "value": 20., "parameter_bounds": [10., 30.], "source_kind": "synthetic",
            "calibration_status": "not_calibrated", "coverage": ["laboratory"],
            "model_assumptions": ["Заданные тестовые значения"], "source_url_or_ref": "test-fixture",
            "retrieval_date": "2026-10-26", "unknown_reason": None, **changes}


def registry(*records, **changes):
    return ParameterRegistry.from_dict({"schema_version": FORMAT, "registry_id": "fixture",
        "configuration_id": "laboratory", "revision": 1, "model_fidelity": "parameter_only",
        "validity_scope": "structural", "parameters": list(records) or [record()], **changes})


def intent():
    """Сохранённая конфигурация, не исполняемая физическая задача."""
    return ExperimentIntent(name="original", goals=Goals(name="empty"), scenario=ScenarioSnapshot(
        name="original", scenario="spacecraft", epoch_utc="2026-01-01T00:00:00Z", horizon_s=1.,
        time_quantum_s=1., profile=EngineProfile(name="unused"), config={
            "resources": {"solar_array": {"area_m2": 8.17, "efficiency_bol": .268,
                                          "degradation_fraction": .30, "source": "navigator_heritage"},
                          "battery": {"capacity_ah": 60., "bus_voltage_v": 28.}},
            "soap_payload": {"spacecraft": {"mass": 4321.}}, "custom": {"retained": [1, 2, 3]}}))


def test_units_and_json_roundtrip_preserve_meaning_and_unknowns():
    passport = registry(record(parameter_id="battery.charge", quantity="charge", unit="Ah",
                               value=10., parameter_bounds=[5., 20.]))
    restored = ParameterRegistry.from_dict(passport.to_dict())
    assert restored == passport and restored.content_hash == passport.content_hash
    assert restored.get("battery.charge").require_value("C") == 36000.
    assert restored.demonstration and restored.to_dict()["validity_scope"] == "structural"
    unknown = registry(record(value=None, unknown_reason="Не измерено", parameter_bounds=[10., 30.]))
    with pytest.raises(PlannerError, match="PARAMETER_VALUE_UNKNOWN"):
        unknown.get("detector.power").require_value()
    assert unknown.get("detector.power").value is None
    assert unknown.get("detector.power").parameter_bounds == (10., 30.)
    with pytest.raises(PlannerError, match="PARAMETER_SOURCE_UNKNOWN"):
        registry(record(source_kind="unknown", value=0., parameter_bounds=None)).get("detector.power").require_value()


@pytest.mark.parametrize("changes,code", [
    ({"unit": "kg"}, "UNIT_INCOMPATIBLE"),
    ({"unit": "not-an-existing-unit"}, "UNIT_INVALID"),
    ({"unit": ""}, "PARAMETER_REGISTRY_INVALID"),
    ({"value": False}, "PARAMETER_REGISTRY_INVALID"),
    ({"value": float("nan")}, "PARAMETER_REGISTRY_INVALID"),
    ({"value": float("inf")}, "PARAMETER_REGISTRY_INVALID"),
    ({"value": 10**400}, "PARAMETER_REGISTRY_INVALID"),
    ({"value": 31.}, "PARAMETER_BOUNDS_INVALID"),
    ({"parameter_bounds": [30., 10.]}, "PARAMETER_REGISTRY_INVALID"),
    ({"parameter_bounds": [None, None]}, "PARAMETER_REGISTRY_INVALID"),
    ({"allowed_values": [10., 30.]}, "PARAMETER_BOUNDS_INVALID"),
    ({"value": None}, "PARAMETER_SOURCE_INVALID"),
    ({"source_url_or_ref": None}, "PARAMETER_SOURCE_INVALID"),
    ({"source_url_or_ref": "  "}, "PARAMETER_REGISTRY_INVALID"),
    ({"retrieval_date": "2026-02-30"}, "PARAMETER_SOURCE_INVALID"),
    ({"retrieval_date": "20261026"}, "PARAMETER_SOURCE_INVALID"),
    ({"source_kind": "flight_confirmed"}, "PARAMETER_SOURCE_INVALID"),
    ({"source_kind": "heritage", "confirmation_ref": "a-flight-receipt"}, "PARAMETER_SOURCE_INVALID"),
    ({"coverage": ["another-instrument"]}, "PARAMETER_PROFILE_MISMATCH"),
    ({"quantity": "undefined-scientific-score"}, "PARAMETER_QUANTITY_UNKNOWN"),
])
def test_bad_parameter_is_rejected_before_any_consumer(changes, code):
    with pytest.raises(PlannerError, match=code):
        registry(record(**changes))


@pytest.mark.parametrize("changes", [
    {"validity_scope": "hardware_certified"}, {"model_fidelity": "soap_native"}, {"revision": 1.0},
    {"revision": True}, {"schema_version": "parameter-registry-future"},
])
def test_structural_passport_cannot_claim_execution_or_change_schema(changes):
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_INVALID"):
        registry(**changes)


def test_direct_typed_constructors_also_validate_and_own_collections():
    raw = record()
    typed = ParameterRecord(**raw)
    raw["coverage"].append("another-instrument")
    raw["parameter_bounds"][1] = 1000.
    assert typed.coverage == ("laboratory",) and typed.parameter_bounds == (10., 30.)
    with pytest.raises(FrozenInstanceError):
        typed.value = 21.
    with pytest.raises(PlannerError, match="PARAMETER_BOUNDS_INVALID"):
        replace(typed, value=40.)
    with pytest.raises(PlannerError, match="PARAMETER_PROFILE_MISMATCH"):
        ParameterRegistry("wrong-family", "another-instrument", 1, (typed,))
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        ParameterRegistry("duplicate", "laboratory", 1, (typed, typed))


def test_count_and_allowed_values_are_physical_constraints():
    with pytest.raises(PlannerError, match="PARAMETER_BOUNDS_INVALID"):
        registry(record(quantity="count", unit="1", value=1.5, parameter_bounds=None))
    count = registry(record(quantity="count", unit="1", value=2, parameter_bounds=[1, 4], allowed_values=[2, 4]))
    assert count.get("detector.power").require_value() == 2
    with pytest.raises(PlannerError, match="PARAMETER_BOUNDS_INVALID"):
        registry(record(allowed_values=[10., 40.]))


def test_conflicting_sources_are_not_averaged_and_merging_keeps_inputs():
    left = registry()
    right = registry(record(parameter_id="detector.other_power", value=25.))
    before = left.to_dict()
    combined = left.merge(right)
    assert len(combined.parameters) == 2 and combined.revision == 2
    assert left.to_dict() == before and len(left.parameters) == len(right.parameters) == 1
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        left.merge(registry(record(value=25.)))
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        registry(record(), record(value=25.))
    assert left.merge(left).get("detector.power").value == 20.
    changed = registry(record(source_url_or_ref="another-source"))
    assert changed.content_hash != left.content_hash


@pytest.mark.parametrize("name", tuple(PRESETS))
def test_all_presets_roundtrip_with_explicit_unknown_physics(name):
    result = navigator_registry(name)
    assert read_registry(registry_product(result)) == result
    assert all(record.value is None for record in result.parameters if record.parameter_id == "receiver.sefd")
    assert result.get("thermal.heat_capacity").value is None
    assert result.get("wheel.momentum_limit").value is None
    assert all(row.coverage == (name,) for row in result.parameters)


def test_generic_sm_arka_and_heritage_are_different_sources():
    generic = navigator_registry("navigator_generic")
    sm = navigator_registry("navigator_sm_project")
    arka = navigator_registry("navigator_arka_project")
    assert generic.get("platform.mass").value is None
    assert generic.get("platform.mass").parameter_bounds == (850., 980.)
    assert generic.get("payload.power_limit").parameter_bounds == (600., 1150.)
    assert sm.get("platform.mass").value == 1770.
    assert sm.get("propellant.capacity").value == 900.
    assert sm.get("science.downlink_rate").require_value("Gbit/s") == pytest.approx(1.2)
    assert sm.get("solar.array_area").value is None
    assert arka.get("platform.mass").value is None
    assert arka.get("main.downlink_cadence").value == 86400.
    assert arka.get("oaim.delivery_deadline").value == 300.
    assert arka.get("science.downlink_rate").value is None
    heritage = navigator_registry("navigator_heritage_reference")
    assert heritage.get("solar.array_area").value == 8.17
    assert heritage.get("battery.capacity").value is None
    assert heritage.get("battery.capacity").parameter_bounds == (0., 70.)
    assert heritage.get("storage.group_count").value * heritage.get("storage.group_capacity").value == 369.6e12
    assert heritage.get("storage.group_capacity").source_kind == "user_assumption"
    assert heritage.get("solar.array_area").source_kind == "heritage"
    with pytest.raises(PlannerError, match="PARAMETER_PROFILE_MISMATCH"):
        generic.merge(sm)
    forged = generic.to_dict(); forged["configuration_id"] = "navigator_sm_project"
    with pytest.raises(PlannerError, match="PARAMETER_PROFILE_MISMATCH"):
        ParameterRegistry.from_dict(forged)


def test_consumer_revalidates_schema_and_hash_after_project_edit():
    product = registry_product(registry())
    wrong = product.to_dict()
    wrong["data_schema"] = {}
    wrong["data"]["parameters"][0]["unit"] = "kg"
    wrong["provenance"]["parameter_registry_hash"] = digest(wrong["data"])
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        read_registry(DataProduct.from_dict(wrong))
    wrong = product.to_dict(); wrong["data"]["parameters"][0]["value"] = 21.
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_CHANGED"):
        read_registry(DataProduct.from_dict(wrong))
    schema = registry_schema(); schema.clear()
    assert registry_schema()["properties"]["schema_version"]["const"] == FORMAT


def test_attach_keeps_physical_configuration_and_rejects_conflicting_value():
    original = intent(); before = original.to_dict()
    product = registry_product(navigator_registry("synthetic_navigator_family"))
    attached = attach_passport(original, product)
    assert original.to_dict() == before
    config = deepcopy(attached.scenario.config)
    binding = config.pop("parameter_registry_binding"); config.pop("parameter_registry")
    assert config == original.scenario.config
    assert attached.scenario.config["soap_payload"]["spacecraft"]["mass"] == 4321.
    assert binding["demonstration"] and binding["registry_hash"] == read_registry(product).content_hash
    original.scenario.config["solar_array"] = "unrelated-data"
    original.scenario.config["resources"]["solar_array"]["area_m2"] = 9.
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        attach_passport(original, product)
    with pytest.raises(PlannerError, match="PARAMETER_PROFILE_MISMATCH"):
        attach_passport(attached, registry_product(navigator_registry("navigator_sm_project")))


def test_capture_preserves_unknown_model_and_marks_legacy_numbers_as_assumptions():
    original = intent(); before = original.to_dict()
    result = capture_existing_registry(original.scenario, configuration_id="my-declared-input")
    assert result.get("battery.capacity").value == 60.
    assert result.get("battery.capacity").source_kind == "user_assumption"
    assert result.get("thermal.heat_capacity").value is None
    assert result.demonstration and original.to_dict() == before
    attached = attach_passport(original, registry_product(result))
    assert attached.scenario.config["resources"] == original.scenario.config["resources"]
    assert attached.scenario.config["custom"] == {"retained": [1, 2, 3]}


def test_oversized_legacy_number_is_a_typed_error_in_capture_and_attachment():
    original = intent()
    original.scenario.config["resources"]["battery"]["capacity_ah"] = 10**400
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_INVALID"):
        capture_existing_registry(original.scenario, configuration_id="oversized-input")
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_INVALID"):
        attach_passport(original, registry_product(navigator_registry("synthetic_navigator_family")))


@pytest.mark.parametrize("consumer", ["resources", "soap"])
def test_l3_rechecks_changed_values_before_resource_or_native_execution(consumer):
    from mission_planner.domain import ScheduleCandidate
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace

    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail("Изменённый паспорт не должен дойти до native")

    current = attach_passport(intent(), registry_product(navigator_registry("synthetic_navigator_family")))
    current.scenario.config["resources"]["solar_array"]["area_m2"] = 9.
    schedule = check_schedule(ScheduleCandidate(name="changed", scenario=current.scenario, goals=current.goals))
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        if consumer == "resources":
            spacecraft_resource_trace(schedule)
        else:
            SoapTwin(simulator=NoNative()).simulate_nominal(schedule)


def test_changed_passport_hash_and_missing_binding_are_not_accepted():
    from mission_planner.plugins.twin.spacecraft.spacecraft_passport import validate_attached_passport
    current = attach_passport(intent(), registry_product(navigator_registry("synthetic_navigator_family")))
    current.scenario.config["parameter_registry"]["revision"] += 1
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_CHANGED"):
        validate_attached_passport(current.scenario)
    current.scenario.config.pop("parameter_registry_binding")
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_CHANGED"):
        validate_attached_passport(current.scenario)
    assert validate_attached_passport(intent().scenario) is None


@pytest.mark.parametrize("name", [None, [], {}, "navigator_imagined"])
def test_unknown_preset_is_a_typed_input_error(name):
    with pytest.raises(PlannerError, match="PARAMETER_PROFILE_UNKNOWN"):
        navigator_registry(name)


def test_real_registered_tasks_store_branch_reopen_and_read_without_simulator(tmp_path):
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("passports"), artifact_store=store)
    original = intent(); planner.project.add_item(original)
    original_hash = original.fingerprint()
    product = planner.run_task(planner.project, task="parameter_passport", preset="synthetic_navigator_family")
    assert isinstance(product, DataProduct)
    attached = planner.run_task(original, task="parameter_passport", passport_name=product.name)
    assert attached.name != original.name and original.fingerprint() == original_hash
    captured = planner.run_task(original, task="capture_parameter_passport", configuration_id="my-input")
    assert read_registry(captured).get("battery.capacity").value == 60.
    store.save(planner.project.name, planner.project)
    reopened = MissionPlanner(store.open("passports"), artifact_store=store)
    current = reopened.project.get_item(product.name)
    before = reopened.project.fingerprint()
    report = reopened.run_task(current, task="parameter_passport_view")
    assert reopened.project.fingerprint() == before
    assert report["registry_hash"] == read_registry(current).content_hash
    assert any(row["value_status"] == "unknown" and row["value"] is None for row in report["rows"])
    assert reopened.project.get_item(original.name).fingerprint() == original_hash
    assert reopened.project.get_item(attached.name).scenario.config["custom"] == {"retained": [1, 2, 3]}
    tasks = reopened.registry.describe_tasks()
    assert tasks["parameter_passport"]["execution_kind"] == "worker"
    assert tasks["parameter_passport_view"]["read_only"]
