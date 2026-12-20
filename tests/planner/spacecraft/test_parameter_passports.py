"""W01: реальные MSB/CAS и малые паспорта; без native, каталогов и обучения."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace

import pytest

from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from planner.errors import PlannerError
from planner.plugins.parameters import (
    FORMAT,
    ParameterRecord,
    ParameterRegistry,
    read_registry,
    registry_product,
    registry_schema,
)
from planner.plugins.parameter_passports import attach_passport, capture_existing_registry
from planner.storage.local_project_store import ProjectStore, digest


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


def device_registry(configuration_id="laboratory"):
    """Явные входы тестового прибора; в библиотеке готовых паспортов нет."""
    return registry(
        record(parameter_id="solar.array_area", quantity="area", unit="m2", value=8.17,
               parameter_bounds=[7., 9.], coverage=[configuration_id]),
        record(parameter_id="battery.capacity", quantity="charge", unit="A h", value=None,
               parameter_bounds=[20., 70.], unknown_reason="Точечное значение не выбрано", coverage=[configuration_id]),
        record(parameter_id="thermal.heat_capacity", quantity="heat_capacity", unit="J/K", value=None,
               parameter_bounds=None, unknown_reason="Не измерено", coverage=[configuration_id]),
        configuration_id=configuration_id)


def intent():
    """Сохранённая конфигурация, не исполняемая физическая задача."""
    return ExperimentIntent(name="original", goals=Goals(name="empty"), scenario=ScenarioSnapshot(
        name="original", scenario="spacecraft", epoch_utc="2026-01-01T00:00:00Z", horizon_s=1.,
        time_quantum_s=1., profile=EngineProfile(name="unused"), config={
            "resources": {"solar_array": {"area_m2": 8.17, "efficiency_bol": .268,
                                          "degradation_fraction": .30, "source": "explicit_test_inputs"},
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
    ({"unit": "kg"}, "1607_UNIT_INCOMPATIBLE"),
    ({"unit": "not-an-existing-unit"}, "1608_UNIT_INVALID"),
    ({"unit": ""}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"value": False}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"value": float("nan")}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"value": float("inf")}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"value": 10**400}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"value": 31.}, "0853_PARAMETER_BOUNDS_INVALID"),
    ({"parameter_bounds": [30., 10.]}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"parameter_bounds": [None, None]}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"allowed_values": [10., 30.]}, "0853_PARAMETER_BOUNDS_INVALID"),
    ({"value": None}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"source_url_or_ref": None}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"source_url_or_ref": "  "}, "0862_PARAMETER_REGISTRY_INVALID"),
    ({"retrieval_date": "2026-02-30"}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"retrieval_date": "20261026"}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"source_kind": "flight_confirmed"}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"source_kind": "heritage", "confirmation_ref": "a-flight-receipt"}, "0864_PARAMETER_SOURCE_INVALID"),
    ({"coverage": ["another-instrument"]}, "0858_PARAMETER_PROFILE_MISMATCH"),
    ({"quantity": "undefined-scientific-score"}, "0860_PARAMETER_QUANTITY_UNKNOWN"),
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
    raw = record(allowed_values=[20., 25.])
    typed = ParameterRecord(**raw)
    raw["coverage"].append("another-instrument")
    raw["parameter_bounds"][1] = 1000.
    raw["allowed_values"].clear()
    typed.to_dict()["model_assumptions"].clear()
    assert typed.allowed_values == (20., 25.) and typed.model_assumptions == ("Заданные тестовые значения",)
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
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        registry(record(), record(unit="kg", value=25.))
    assert left.merge(left).get("detector.power").value == 20.
    changed = registry(record(source_url_or_ref="another-source"))
    assert changed.content_hash != left.content_hash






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
    product = registry_product(device_registry())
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
        attach_passport(attached, registry_product(device_registry("another-device")))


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
        attach_passport(original, registry_product(device_registry()))


@pytest.mark.parametrize("consumer", ["resources", "soap"])
def test_l3_rechecks_changed_values_before_resource_or_native_execution(consumer):
    from planner.domain import ScheduleCandidate
    from planner.plugins.scheduler.checker import check_schedule
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace

    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail("Изменённый паспорт не должен дойти до native")

    current = attach_passport(intent(), registry_product(device_registry()))
    current.scenario.config["resources"]["solar_array"]["area_m2"] = 9.
    schedule = check_schedule(ScheduleCandidate(name="changed", scenario=current.scenario, goals=current.goals))
    with pytest.raises(PlannerError, match="PARAMETER_CONFLICT"):
        if consumer == "resources":
            spacecraft_resource_trace(schedule)
        else:
            SoapTwin(simulator=NoNative()).simulate_nominal(schedule)


def test_changed_passport_hash_and_missing_binding_are_not_accepted():
    from planner.plugins.twin.spacecraft.telemetry.passport import validate_attached_passport
    current = attach_passport(intent(), registry_product(device_registry()))
    assert validate_attached_passport(current.scenario) == current.scenario.config["parameter_registry_binding"]["rows"]
    current.scenario.config["parameter_registry"]["revision"] += 1
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_CHANGED"):
        validate_attached_passport(current.scenario)
    current.scenario.config.pop("parameter_registry_binding")
    with pytest.raises(PlannerError, match="PARAMETER_REGISTRY_CHANGED"):
        validate_attached_passport(current.scenario)
    assert validate_attached_passport(intent().scenario) is None




def test_real_registered_tasks_store_branch_reopen_and_read_without_simulator(tmp_path):
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("passports"), artifact_store=store)
    original = intent(); planner.project.add_item(original)
    original_hash = original.fingerprint()
    product = planner.run_task(planner.project, task="parameter_passport", registry=device_registry().to_dict())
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


def test_named_preset_cannot_supply_hidden_hardware_inputs():
    planner = MissionPlanner(MissionProject(name='explicit-passports'))
    before = planner.project.fingerprint()
    with pytest.raises(PlannerError, match='PARAMETER_REQUEST_INVALID'):
        planner.validate_request('run_task', planner.project,
            {'task': 'parameter_passport', 'preset': 'navigator_generic'})
    assert planner.project.fingerprint() == before


def test_resource_units_match_the_form_help_and_passport():
    from planner.plugins.experiment.spacecraft.configuration_help import entries
    from planner.plugins.experiment.spacecraft.forms.resources import resource_fields
    from planner.plugins.twin.spacecraft.telemetry.passport import BINDINGS
    from planner.plugins.twin.spacecraft.telemetry.units import CONFIGURATION_UNITS

    form = resource_fields()['properties']
    help_units = {tuple(entry['path'][1:]): entry['unit'] for entry in entries()}
    labels = {'A h': 'Ah', 'm2': 'm²', 'W/m2': 'W/m²'}
    for group in ('battery', 'thermal', 'solar_array'):
        for name, schema in form[group]['properties'].items():
            if schema.get('type') != 'number':
                continue
            path = ('resources', group, name)
            unit = schema['x-unit']
            assert CONFIGURATION_UNITS['.'.join(path)] == unit
            assert help_units[path] == labels.get(unit, unit)
    for binding in BINDINGS.values():
        assert CONFIGURATION_UNITS['.'.join(binding.path)] == binding.unit
    form['battery']['properties']['capacity_ah']['minimum'] = -1
    assert 'minimum' not in resource_fields()['properties']['battery']['properties']['capacity_ah']


def test_registry_validates_real_records_without_synthetic_passports(monkeypatch):
    from planner.plugins import parameters

    checked = []
    validate = parameters.validate_science_data

    def observe(data, *args, **kwargs):
        checked.append(data.get("registry_id", data.get("parameter_id")))
        return validate(data, *args, **kwargs)

    monkeypatch.setattr(parameters, "validate_science_data", observe)
    passport = registry(record(), record(parameter_id="detector.bias"))
    assert checked.count("fixture") == 1
    assert "record-check" not in checked
    assert len(checked) <= 3
    assert passport.get("detector.bias").value == 20.
