"""Раздельные паспорта семейства «Навигатор» для исследовательских сценариев.

Опубликованная масса платформы не является полной массой SOAP spacecraft.
Ни один паспорт не устанавливает неизвестные параметры аппаратуры. Проектные,
наследуемые и синтетические значения сохраняют разные источники и coverage.
"""

from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRecord, ParameterRegistry

RETRIEVED = "2026-10-26"
LAVOCHKIN = "https://www.laspace.ru/ru/activities/products/platformy/bmss-navigadtor/"
MILLIMETRON = "https://www.millimetron.ru/en/general/space-bus"
ARKA = "https://onznews.wdcb.ru/oct26/sovet-ran-po-kosmosu-perspektivy-proektov-spektr-m-i-arka-m.html"
HERITAGE = "docs/scenarios/spacecraft/RESOURCES.md"
REQUEST = "docs/TZ_FULL.md#3-модель-бмсс-навигатор-и-её-варианты"

PRESETS = {
    "navigator_generic": "Общее семейство «Навигатор»",
    "navigator_sm_project": "«Навигатор-СМ»: опубликованный проект",
    "navigator_arka_project": "«Арка-М»: опубликованная концепция",
    "navigator_spectr_r_reference": "«Спектр-Р»: отдельный reference, параметры требуют источников",
    "navigator_spectr_rg_reference": "«Спектр-РГ»: отдельный reference, параметры требуют источников",
    "navigator_heritage_reference": "Наследуемая модель ресурсов",
    "synthetic_navigator_family": "Синтетическое семейство для исследования чувствительности",
}

# Физический смысл объявлен предметной композицией, а размерности проверяет
# общий паспорт. Параметр платформы не автоматически присваивается полю native.
DEFINITIONS = {
    "platform.mass": ("Масса платформы, без отождествления с полной массой КА", "mass", "kg"),
    "payload.power_limit": ("Максимальная электрическая мощность для полезной нагрузки", "power", "W"),
    "propellant.capacity": ("Максимальная масса заправляемого топлива", "mass", "kg"),
    "solar.array_area": ("Активная площадь солнечных батарей", "area", "m2"),
    "solar.efficiency_bol": ("КПД фотоэлементов в начале эксплуатации", "dimensionless", "1"),
    "solar.degradation_fraction": ("Утрата начального КПД в объявленной модели", "dimensionless", "1"),
    "battery.capacity": ("Ёмкость аккумулятора как электрический заряд", "charge", "A h"),
    "battery.bus_voltage": ("Напряжение шины для пересчёта Ah в энергию", "voltage", "V"),
    "thermal.heat_capacity": ("Тепловая ёмкость выбранного изотермического узла", "heat_capacity", "J/K"),
    "thermal.emissivity": ("Излучательная способность радиатора выбранного узла", "dimensionless", "1"),
    "thermal.radiator_area": ("Площадь радиатора выбранного узла", "area", "m2"),
    "thermal.max_temperature": ("Верхняя допустимая температура выбранного узла", "temperature", "K"),
    "wheel.momentum_limit": ("Предел момента отдельного ротора; не сумма по осям", "angular_momentum", "N m s"),
    "science.downlink_rate": ("Опубликованный предел канала научной информации", "data_rate", "bit/s"),
    "storage.group_capacity": ("Ёмкость одной логической группы SSD", "data_volume", "byte"),
    "storage.group_count": ("Количество логических групп SSD", "count", "1"),
    "radio.channel_rate": ("Полезная скорость одного модельного БРТК", "data_rate", "bit/s"),
    "radio.channel_count": ("Количество модельных БРТК", "count", "1"),
    "receiver.sefd": ("SEFD выбранного приёмника и полосы", "flux_density", "Jy"),
    "main.downlink_cadence": ("Период передачи данных основного аппарата", "time", "s"),
    "oaim.delivery_deadline": ("Целевая задержка доставки ОАИМ потребителю", "time", "s"),
}


def _record(configuration, identifier, *, value=None, bounds=None, kind="unknown", source=None,
            assumptions=(), reason=None):
    """Создать запись с физическим смыслом, явной применимостью и датой ревизии."""
    label, quantity, unit = DEFINITIONS[identifier]
    if value is None and reason is None:
        reason = ("Источник задаёт диапазон или предел; точечное значение не выбрано" if bounds is not None
                  else "В проверенных источниках нет значения для этой конфигурации и прибора")
    return ParameterRecord(parameter_id=identifier, label=label, quantity=quantity, unit=unit, value=value,
                           parameter_bounds=bounds, source_kind=kind, calibration_status="not_calibrated",
                           coverage=(configuration,), model_assumptions=tuple(assumptions),
                           source_url_or_ref=source, retrieval_date=RETRIEVED, unknown_reason=reason)


def navigator_registry(configuration_id):
    """Вернуть независимый паспорт пресета; неизвестные поля никогда не нулевые."""
    if not isinstance(configuration_id, str) or configuration_id not in PRESETS:
        raise PlannerError("PARAMETER_PROFILE_UNKNOWN", "Неизвестный паспорт конфигурации",
                           configuration_id=configuration_id)
    selected = [key for key in DEFINITIONS if not key.startswith(("main.", "oaim."))]
    if configuration_id == "navigator_arka_project":
        selected = [key for key in DEFINITIONS if key != "receiver.sefd"]
    elif configuration_id in {"navigator_generic", "navigator_spectr_rg_reference"}:
        selected.remove("receiver.sefd")
    records = {key: _record(configuration_id, key) for key in selected}

    def published(key, value=None, bounds=None, *, source, assumptions):
        records[key] = _record(configuration_id, key, value=value, bounds=bounds,
                               kind="project_published", source=source, assumptions=assumptions)

    if configuration_id == "navigator_generic":
        published("platform.mass", bounds=(850., 980.), source=LAVOCHKIN,
                  assumptions=("Диапазон семейства, не масса Навигатора-СМ", "Страница проверена по поисковому индексу; прямой HTTP timeout"))
        published("payload.power_limit", bounds=(600., 1150.), source=LAVOCHKIN,
                  assumptions=("Мощность для ПН, не суммарная генерация энергосистемы",))
        published("propellant.capacity", value=570., source=LAVOCHKIN,
                  assumptions=("Максимальная заправка общего семейства; не фактический остаток топлива",))
    elif configuration_id == "navigator_sm_project":
        published("platform.mass", value=1770., source=MILLIMETRON,
                  assumptions=("Проектная масса платформы; не полная масса тела spacecraft в SOAP",))
        published("propellant.capacity", value=900., source=MILLIMETRON,
                  assumptions=("Максимальная заправка; не начальная масса топлива любого сценария",))
        published("science.downlink_rate", value=1.2e9, source=MILLIMETRON,
                  assumptions=("Проектный канал; не скорость уникальных данных пары БРТК",
                               "Упоминание 15 Gbit/s относится к НИОКР, не к этому паспорту",))
    elif configuration_id == "navigator_arka_project":
        published("main.downlink_cadence", value=86400., source=ARKA,
                  assumptions=("Суточный цикл моделируется 86400 SI s; фактические контакты задаются отдельно",
                               "Основной аппарат передаёт на РТ-22; это отдельный от ОАИМ поток",))
        published("oaim.delivery_deadline", value=300., source=ARKA,
                  assumptions=("Проектная цель пяти минут, не измеренная задержка",
                               "ОАИМ отделяется и имеет собственный радиоканал 24/7",))
    elif configuration_id in {"navigator_heritage_reference", "synthetic_navigator_family"}:
        synthetic = configuration_id == "synthetic_navigator_family"
        kind, source = ("synthetic", REQUEST) if synthetic else ("heritage", HERITAGE)
        entries = {
            "solar.array_area": (8.17, (7., 9.) if synthetic else None),
            "solar.efficiency_bol": (.268, (.2, .3) if synthetic else None),
            "solar.degradation_fraction": (.30, (0., .4) if synthetic else None),
            "battery.capacity": (None, (20. if synthetic else 0., 70.)),
            "storage.group_capacity": (52.8e12, None), "storage.group_count": (7, None),
            "radio.channel_rate": (600e6, None), "radio.channel_count": (2, None),
        }
        for key, (value, bounds) in entries.items():
            record_kind = kind if synthetic or key.startswith("solar.") else "user_assumption"
            records[key] = _record(configuration_id, key, value=value, bounds=bounds, kind=record_kind, source=source,
                assumptions=(("Диапазон для sensitivity вокруг reference; не оценка инженерной неопределённости",
                              "Не подтверждён для Навигатора-СМ, Арки-М, Спектра-Р или Спектра-РГ")
                             if synthetic else ("Исходная модель ресурсов; применимость к конкретному КА не подтверждена",)))
    # Spectr-R/RG сохраняют неизвестные параметры: общие семейные числа не
    # становятся данными конкретного лётного аппарата через имя пресета.
    return ParameterRegistry(registry_id=configuration_id, configuration_id=configuration_id,
                             revision=1, parameters=tuple(records.values()))
