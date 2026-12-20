"""Поля имеющихся балансов энергии, тепла и памяти, без подстановки значений."""

from planner.plugins.experiment.forms.inputs import (
    array, enum_field, number, object_fields, required_group, string_field,
)
from planner.plugins.experiment.spacecraft.configuration_help import RESOURCE_TEXT
from planner.plugins.twin.spacecraft.telemetry.units import RESOURCE_INPUTS


def named_map(title, item, key_title, prefix):
    """Именованная коллекция приборов, режимов или маршрутов без готовых значений."""
    return {
        "type": "object",
        "title": title,
        "additionalProperties": item,
        "x-key-title": key_title,
        "x-key-prefix": prefix,
    }


def resource_fields():
    """Объявить поля существующих ресурсных моделей и условных часов доставки."""
    def numbers(group):
        return {key: number(RESOURCE_TEXT[group][key][0], field.unit, **field.bounds)
                for key, field in RESOURCE_INPUTS[group].items()}

    profile = array(
        "Профиль мощности",
        required_group(
            "Интервал мощности",
            {
                "start_s": number("Начало", "s", minimum=0),
                "end_s": number("Конец", "s", exclusiveMinimum=0),
                "value": number("Мощность", "W", minimum=0),
            },
        ),
        1,
    )
    solar = {
        **numbers("solar_array"),
        "illumination_model": {"const": "sun_tracking_unshadowed", "x-hidden": True},
        "source": string_field("Источник параметров панелей"),
        "flight_value_confirmed": {"type": "boolean", "title": "Параметры подтверждены данными аппаратуры"},
    }
    # Сначала редактируют температуры узла и стока, затем баланс и параметры интегратора.
    thermal = numbers("thermal")
    temperatures = {key: thermal.pop(key) for key in
                    ("initial_temperature_k", "min_temperature_k", "max_temperature_k", "sink_temperature_k")}
    route = required_group(
        "Маршрут данных",
        {
            "receiver_id": string_field("Логический получатель"),
            "latency_parameter": string_field("Параметр времени передачи из калибровки"),
        },
    )
    return object_fields(
        "Энергия, память и тепловые условия",
        {
            "battery": required_group("Аккумулятор и шина", numbers("battery")),
            "storage": object_fields(
                "Накопители и доставка",
                {
                    "capacity_bytes": array(
                        "Ёмкости групп памяти", number("Ёмкость", "byte", exclusiveMinimum=0), 1
                    ),
                    "initial_used_bytes": array(
                        "Начальное заполнение тех же групп", number("Заполнено", "byte", minimum=0), 1
                    ),
                    "fifo_tracking": {"type": "boolean", "title": "Учитывать происхождение записей FIFO"},
                    "readout_policy": enum_field(
                        "Разделение параллельных потоков",
                        {"proportional": "Пропорционально скоростям чтения"},
                        description="Если не задано, неоднозначное распределение данных остаётся неизвестным.",
                    ),
                    "delivery_clock": object_fields(
                        "Часы доставки по станциям",
                        {
                            "model": enum_field(
                                "Модель часов",
                                {
                                    "common_receiver_constant_delay": "Общие часы одного получателя",
                                    "station_receiver_constant_delays": "Отдельные маршруты станций",
                                },
                            ),
                            "receiver_id": string_field("Получатель для общих часов"),
                            "latency_parameter": string_field("Параметр задержки общих часов из калибровки"),
                            "routes": named_map("Маршруты станций", route, "ID станции приёма", "station"),
                        },
                        ("model",),
                    ),
                },
                ("capacity_bytes", "initial_used_bytes"),
            ),
            "formatter": object_fields(
                "Форматтер и режимы приборов",
                {
                    "receiver_groups": array(
                        "Группы приборов",
                        string_field("Имя группы"),
                        1,
                        uniqueItems=True,
                    ),
                    "idle_power_w": number("Мощность вне записи", "W", minimum=0),
                    "authoritative_mode_power_w": named_map(
                        "Мощность режимов",
                        number("Мощность", "W", minimum=0),
                        "Режим или сочетание групп через +",
                        "mode",
                    ),
                },
                ("idle_power_w",),
            ),
            "cryogenic_receiver_groups": array(
                "Группы, требующие криоконтура",
                string_field("Имя группы"),
                uniqueItems=True,
            ),
            "cryocooler_available": {"type": "boolean", "title": "Криоконтур доступен"},
            "solar_generation_w": {**profile, "title": "Заданная мощность солнечных панелей на шине"},
            "solar_array": {
                **required_group("Выработка следящих панелей без затенения", solar),
                "description": "Задайте эту модель либо готовый профиль мощности на шине.",
            },
            "base_power_w": {**profile, "title": "Базовая электрическая нагрузка"},
            "thermal": required_group("Тепловой баланс одного узла", {**temperatures, **thermal}),
            "initial_propellant_kg": number("Начальный запас рабочего тела", "kg", minimum=0),
            "propellant_reserve_kg": number("Резерв рабочего тела", "kg", minimum=0),
            "integration_step_s": number("Шаг ресурсного расчёта", "s", exclusiveMinimum=0),
        },
        (
            "battery",
            "storage",
            "formatter",
            "cryocooler_available",
            "base_power_w",
            "initial_propellant_kg",
            "propellant_reserve_kg",
            "integration_step_s",
        ),
    )
