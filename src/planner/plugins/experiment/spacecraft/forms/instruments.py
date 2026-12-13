"""Объявления приборов и передатчиков для общего состава эксперимента."""

from planner.plugins.experiment.forms.inputs import (
    array, enum_field, measurement_model_field, number, object_fields, required_group, string_field,
)
from planner.plugins.experiment.spacecraft.forms.hardware import vector
from planner.plugins.experiment.spacecraft.forms.resources import named_map


def instrumentation_fields():
    """Поля фиксированного прибора и передатчика, использующих состояние корпуса."""

    def names(title):
        return array(title, string_field("Имя"), 1, uniqueItems=True)

    fractions = array("Доли по группам накопителя", number("Доля", "1", minimum=0, maximum=1), 1)
    stream = object_fields(
        "Цифровой поток",
        {
            "sample_rate_hz": number("Частота отсчётов", "Hz", exclusiveMinimum=0),
            "bits_per_sample": {"type": "integer", "title": "Бит на отсчёт", "const": 2, "default": 2},
            "streams": {"type": "integer", "title": "Число потоков", "minimum": 1},
            "representation": enum_field(
                "Представление",
                {"real": "Вещественные отсчёты", "iq": "Комплексные I/Q"},
            ),
            "band": string_field("Группа записи"),
            "group_fractions": fractions,
        },
        ("sample_rate_hz", "bits_per_sample", "streams", "representation", "group_fractions"),
    )
    instrument = object_fields(
        "Наблюдательный прибор",
        {
            "title": string_field("Название прибора"),
            "mount": required_group(
                "Размещение на аппарате",
                {
                    "position_m": vector("Положение опорной точки", "m", 3, ["X", "Y", "Z"]),
                    "quaternion_wxyz": vector(
                        "Поворот осей прибора: w, x, y, z", "1", 4, ["w", "x", "y", "z"]
                    ),
                },
            ),
            "measurement_model": measurement_model_field(),
            "pointing_frame": enum_field(
                "Оси наведения",
                {"primary": "Основной телескоп", "mounted": "Оси установленного прибора"},
            ),
            "observation_contract": required_group(
                "Условия наблюдения и запись",
                {
                    "roll_rad": number("Крен", "rad"),
                    "pointing_tolerance_rad": number("Допуск наведения", "rad", exclusiveMinimum=0),
                    "partial_science_allowed": {"type": "boolean", "title": "Допускать частичное наблюдение"},
                    "instrument": object_fields(
                        "Нагрузка и потоки",
                        {
                            "name": {"type": "string", "x-hidden": True},
                            "provenance": object_fields(
                                "Происхождение параметров прибора",
                                {
                                    "source_ref": string_field("Источник или пояснение"),
                                    "kind": enum_field(
                                        "Основание значений",
                                        {
                                            "user_assumption": "Допущение",
                                            "synthetic": "Учебные значения",
                                            "measurement": "Измерения",
                                            "project": "Проектные данные",
                                        },
                                    ),
                                },
                                ("source_ref",),
                            ),
                            "exclusive_resources": names("Занимаемые ресурсы"),
                            "additional_power_w": number("Дополнительная мощность", "W", minimum=0),
                            "bands": names("Используемые группы записи"),
                            "recording_streams": array("Потоки записи", stream, 1),
                        },
                        (
                            "provenance",
                            "exclusive_resources",
                            "additional_power_w",
                            "bands",
                            "recording_streams",
                        ),
                    ),
                },
            ),
        },
        ("title", "mount", "observation_contract"),
    )
    axes = ["Азимут", "Угол места"]
    drive = {
        "initial_deg": vector("Начальные углы", "deg", 2, axes),
        "max_speed_deg_s": vector("Предельные скорости", "deg/s", 2, axes),
        "acceleration_deg_s2": vector("Предельные ускорения", "deg/s2", 2, axes),
        "prepoint_s": number("Время на наведение до передачи", "s", minimum=0),
        "source": string_field("Источник параметров привода"),
    }
    mounting = {
        "axis_drive": required_group("Привод передатчика", drive),
        "mount_to_body_matrix": array(
            "Матрица осей антенны в корпусе", vector("Строка матрицы", "1", 3), 3, maxItems=3
        ),
        "az_limits_deg": vector("Пределы азимута", "deg", 2, ["Нижний", "Верхний"]),
        "el_limits_deg": vector("Пределы угла места", "deg", 2, ["Нижний", "Верхний"]),
        "ground_min_elevation_deg": number(
            "Минимальная высота аппарата над станцией", "deg", minimum=-90, maximum=90
        ),
        "beam_deg": number("Ширина луча", "deg", exclusiveMinimum=0, maximum=180),
        "attitude_knowledge_deg": number("Ошибка знания ориентации", "deg", minimum=0),
        "rate_knowledge_deg_s": number("Ошибка знания угловой скорости", "deg/s", minimum=0),
        "max_direction_rate_deg_s": number("Предел скорости направления", "deg/s", exclusiveMinimum=0),
    }
    transmitter = required_group(
        "Бортовой передатчик",
        {
            "title": string_field("Название передатчика"),
            "channel_id": {"type": "string", "title": "Канал", "enum": ["a", "b"]},
            "rate_bps": number("Полезная цифровая скорость", "bit/s", exclusiveMinimum=0),
            "additional_power_w": number("Дополнительная мощность команды", "W", minimum=0),
            "group_fractions": fractions,
            "capacity_source": string_field("Источник значения скорости"),
            "mount": required_group("Крепление и пределы антенны", mounting),
        },
    )
    return {
        "system_instruments": named_map(
            "Приборы наблюдения", instrument, "Идентификатор прибора", "instrument"
        ),
        "system_transmitters": named_map("Передатчики", transmitter, "Идентификатор передатчика", "radio"),
    }
