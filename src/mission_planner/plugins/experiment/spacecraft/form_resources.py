"""Поля имеющихся балансов энергии, тепла и памяти, без подстановки значений."""

from mission_planner.plugins.experiment.input_forms import number, object_fields
from mission_planner.plugins.experiment.spacecraft.form_hardware import array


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
    battery_fields = {
        key: number(title, "A h", minimum=0)
        for key, title in (
            ("initial_charge_ah", "Начальный заряд"),
            ("capacity_ah", "Ёмкость"),
            ("reserve_ah", "Резерв заряда"),
            ("critical_ah", "Критический заряд"),
        )
    }
    battery_fields.update(
        bus_voltage_v=number("Напряжение шины", "V", exclusiveMinimum=0),
        charge_efficiency=number("КПД заряда", "1", exclusiveMinimum=0, maximum=1),
        discharge_efficiency=number("КПД разряда", "1", exclusiveMinimum=0, maximum=1),
    )
    profile = array(
        "Профиль мощности",
        object_fields(
            "Интервал мощности",
            {
                "start_s": number("Начало", "s", minimum=0),
                "end_s": number("Конец", "s", exclusiveMinimum=0),
                "value": number("Мощность", "W", minimum=0),
            },
            ("start_s", "end_s", "value"),
        ),
        1,
    )
    solar = {
        "area_m2": number("Площадь", "m2", exclusiveMinimum=0),
        "efficiency_bol": number("КПД в начале эксплуатации, BOL", "1", exclusiveMinimum=0, maximum=1),
        "degradation_fraction": number("Доля деградации", "1", minimum=0, maximum=1),
        "bus_efficiency": number("КПД доставки на шину", "1", exclusiveMinimum=0, maximum=1),
        "solar_irradiance_w_m2": number("Поток излучения", "W/m2", exclusiveMinimum=0),
        "illumination_model": {"const": "sun_tracking_unshadowed", "x-hidden": True},
        "source": {"type": "string", "title": "Источник параметров панелей", "minLength": 1},
        "flight_value_confirmed": {"type": "boolean", "title": "Параметры подтверждены данными аппаратуры"},
    }
    thermal = {
        key: number(title, "K", minimum=0)
        for key, title in (
            ("initial_temperature_k", "Начальная температура"),
            ("min_temperature_k", "Нижняя граница"),
            ("max_temperature_k", "Верхняя граница"),
            ("sink_temperature_k", "Температура стока"),
        )
    }
    thermal.update(
        {
            "heat_capacity_j_k": number("Теплоёмкость узла", "J/K", exclusiveMinimum=0),
            "emissivity": number("Излучательная способность", "1", minimum=0, maximum=1),
            "radiator_area_m2": number("Площадь радиатора", "m2", exclusiveMinimum=0),
            "external_heat_w": number("Внешний нагрев", "W", minimum=0),
            "electrical_heat_fraction": number(
                "Доля электрической нагрузки в тепле", "1", minimum=0, maximum=1
            ),
            "tolerance_k": number("Численный допуск температуры", "K", exclusiveMinimum=0),
            "max_step_s": number("Предельный шаг теплового расчёта", "s", exclusiveMinimum=0),
        }
    )
    route = object_fields(
        "Маршрут данных",
        {
            "receiver_id": {"type": "string", "title": "Логический получатель", "minLength": 1},
            "latency_parameter": {
                "type": "string",
                "title": "Параметр времени транспорта из паспорта",
                "minLength": 1,
            },
        },
        ("receiver_id", "latency_parameter"),
    )
    return object_fields(
        "Энергия, память и тепловые условия",
        {
            "battery": object_fields("Аккумулятор и шина", battery_fields, tuple(battery_fields)),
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
                    "readout_policy": {
                        "type": "string",
                        "title": "Разделение параллельных потоков",
                        "enum": ["proportional"],
                        "x-enum-labels": {"proportional": "Пропорционально скоростям чтения"},
                        "description": "Если не задано, неоднозначное распределение данных остаётся неизвестным.",
                    },
                    "delivery_clock": object_fields(
                        "Часы доставки по станциям",
                        {
                            "model": {
                                "type": "string",
                                "title": "Модель часов",
                                "enum": [
                                    "common_receiver_constant_delay",
                                    "station_receiver_constant_delays",
                                ],
                                "x-enum-labels": {
                                    "common_receiver_constant_delay": "Общие часы одного получателя",
                                    "station_receiver_constant_delays": "Отдельные маршруты станций",
                                },
                            },
                            "receiver_id": {
                                "type": "string",
                                "title": "Получатель для общих часов",
                                "minLength": 1,
                            },
                            "latency_parameter": {
                                "type": "string",
                                "title": "Параметр общих часов из паспорта",
                                "minLength": 1,
                            },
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
                        {"type": "string", "title": "Имя группы", "minLength": 1},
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
                {"type": "string", "title": "Имя группы", "minLength": 1},
                uniqueItems=True,
            ),
            "cryocooler_available": {"type": "boolean", "title": "Криоконтур доступен"},
            "solar_generation_w": {**profile, "title": "Заданная мощность солнечных панелей на шине"},
            "solar_array": {
                **object_fields("Выработка следящих панелей без затенения", solar, tuple(solar)),
                "description": "Задайте эту модель либо готовый профиль мощности на шине.",
            },
            "base_power_w": {**profile, "title": "Базовая электрическая нагрузка"},
            "thermal": object_fields("Тепловой баланс одного узла", thermal, tuple(thermal)),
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
