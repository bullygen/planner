"""Физический вход аппарата для общей программы, через обычный MSB configure."""

from datetime import datetime

from planner.domain import ExperimentIntent
from planner.errors import PlannerError
from planner.plugins.experiment.input_forms import number, object_fields, physical_input_form
from planner.plugins.experiment.spacecraft.form_hardware import array, orientation_fields, soap_fields
from planner.plugins.experiment.spacecraft.form_instruments import instrumentation_fields
from planner.plugins.experiment.spacecraft.form_resources import resource_fields


def prepare_spacecraft_input(data):
    """Вывести только повторные часы, количества элементов и служебное имя прибора."""
    scene = data["scenario"]
    payload = scene["config"]["soap_payload"]
    payload["simulation"].update(start_time=scene["epoch_utc"].removesuffix("Z"), interval=scene["horizon_s"])
    for name, group in payload.get("geometry", {}).items():
        if (
            name in ("polygons", "solar_panels")
            and isinstance(group, dict)
            and isinstance(group.get("parameters"), list)
        ):
            group["count"] = len(group["parameters"])
    for name, group in payload.get("control_systems", {}).items():
        if (
            name in ("reaction_wheels", "pulse_engines")
            and isinstance(group, dict)
            and isinstance(group.get("parameters"), list)
        ):
            group["count"] = len(group["parameters"]) * (4 if name == "reaction_wheels" else 1)
    for item in scene["config"].get("system_instruments", {}).values():
        item["observation_contract"]["instrument"].setdefault("name", item["title"])
    return data


def validate_spacecraft_input(data):
    """Проверить контракт адаптера и существующие проверки подсистем без запуска SOAP."""
    from planner.runtime.engines.dependencies import require_module
    require_module("soap_adapter", extra="models", package="asc-soap-adapter")
    from soap_adapter.payload import validate_payload

    from planner.physics.astrometry.geometry import eop_values, source_coordinates
    from planner.physics.instrumentation.instrument_bands import cryogenic_groups
    from planner.physics.spacecraft.orientation import validate_orientation_configuration
    from planner.plugins.twin.spacecraft.spacecraft_battery import validate_battery
    from planner.plugins.twin.spacecraft.spacecraft_delivery_clock import delivery_clock
    from planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
    from planner.plugins.twin.spacecraft.spacecraft_wheels import validated_wheel_limits
    from planner.plugins.experiment.spacecraft.system_program import instrument_definitions
    from planner.plugins.experiment.spacecraft.system_transfers import transmitter_definitions

    try:
        epoch = datetime.fromisoformat(data["scenario"]["epoch_utc"])
        if epoch.utcoffset() is None or epoch.utcoffset().total_seconds() != 0:
            raise ValueError("UTC")
    except ValueError as error:
        raise PlannerError(
            "INPUT_FORM_VALUE_INVALID", "Укажите полную эпоху с явным UTC.", field=["scenario", "epoch_utc"]
        ) from error
    intent = ExperimentIntent.from_dict(data)
    scene = intent.scenario
    issues = validate_payload(scene.config["soap_payload"])
    if issues:
        raise PlannerError(
            "INPUT_FORM_VALUE_INVALID",
            "Проверьте параметры модели движения SoapAdapter: " + issues[0].message,
            field=["scenario", "config", "soap_payload"],
            issue_code=issues[0].code,
        )
    validated_wheel_limits(scene.config)
    validate_battery(scene)
    validate_thermal(scene)
    validate_orientation_configuration(scene.config["orientation"])
    eop_values(scene.config)
    for source in scene.config["sources"]:
        source_coordinates(source)
    instrument_definitions(intent)
    transmitter_definitions(intent)
    resources = scene.config["resources"]
    cryogenic_groups(resources)
    if ("solar_array" in resources) == ("solar_generation_w" in resources):
        raise PlannerError(
            "INPUT_FORM_VALUE_INVALID",
            "Выберите одну модель питания: панели или готовый профиль мощности.",
            field=["scenario", "config", "resources"],
        )
    storage = resources["storage"]
    if len(storage["capacity_bytes"]) != len(storage["initial_used_bytes"]) or any(
        used > capacity for used, capacity in zip(storage["initial_used_bytes"], storage["capacity_bytes"])
    ):
        raise PlannerError(
            "INPUT_FORM_VALUE_INVALID",
            "Начальное заполнение должно соответствовать ёмкостям тех же групп.",
            field=["scenario", "config", "resources", "storage"],
        )
    if storage.get("readout_policy") not in (None, "proportional"):
        raise PlannerError("STORAGE_READOUT_POLICY_INVALID", "Неизвестное правило распределения потоков")
    delivery_clock(scene)


def spacecraft_input_form():
    """Пустая физическая постановка: орбита, корпус, приводы, ресурсы и оборудование."""
    source = object_fields(
        "Источник ICRF",
        {
            "source_id": {"type": "string", "title": "Идентификатор источника", "minLength": 1},
            "ra_rad": number("Прямое восхождение", "rad", minimum=0, exclusiveMaximum=6.283185307179586),
            "dec_rad": number("Склонение", "rad", minimum=-1.5707963267948966, maximum=1.5707963267948966),
            "frame": {"const": "ICRF", "x-hidden": True},
            "mode": {"const": "point", "x-hidden": True},
            "priority": number("Приоритет", "1", minimum=0),
            "scientific_value": number("Заданная ценность полного наблюдения", "1", minimum=0),
            "urgency": number("Срочность", "1", minimum=0),
        },
        ("source_id", "ra_rad", "dec_rad", "frame", "mode", "priority", "scientific_value", "urgency"),
    )
    config = object_fields(
        "Физические входы аппарата",
        {
            "soap_payload": soap_fields(),
            "soap_timeout_s": number("Предел времени одного запуска SOAP", "s", exclusiveMinimum=0),
            "wheel_momentum_limits_nms": array(
                "Предел момента каждого маховика", number("Предел момента", "N m s", exclusiveMinimum=0), 4
            ),
            "orientation": orientation_fields(),
            "resources": resource_fields(),
            "sources": array("Источники наблюдений", source, **{"x-unique-key": "source_id"}),
            "eop": object_fields(
                "Параметры вращения Земли",
                {
                    "xp_rad": number("Полюс X", "rad"),
                    "yp_rad": number("Полюс Y", "rad"),
                    "dut1_s": number("UT1 − UTC", "s"),
                },
                ("xp_rad", "yp_rad", "dut1_s"),
            ),
            **instrumentation_fields(),
        },
        (
            "soap_payload",
            "soap_timeout_s",
            "wheel_momentum_limits_nms",
            "orientation",
            "resources",
            "sources",
            "eop",
        ),
    )
    return physical_input_form(
        title="Физическая модель аппарата и его приборы",
        scenario="spacecraft",
        frame="ICRF",
        config_schema=config,
        twin="soap",
        prepare=prepare_spacecraft_input,
        validate=validate_spacecraft_input,
    )
