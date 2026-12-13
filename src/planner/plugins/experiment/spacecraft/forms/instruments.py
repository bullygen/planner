"""Объявления приборов и передатчиков для общего состава эксперимента."""

from planner.plugins.experiment.forms.inputs import measurement_model_field, number, object_fields
from planner.plugins.experiment.spacecraft.forms.hardware import array, vector
from planner.plugins.experiment.spacecraft.forms.resources import named_map


def instrumentation_fields():
    """Поля фиксированного прибора и передатчика, использующих состояние корпуса."""

    def names(title):
        return array(title, {"type": "string", "title": "Имя", "minLength": 1}, 1, uniqueItems=True)

    fractions = array("Доли по группам накопителя", number("Доля", "1", minimum=0, maximum=1), 1)
    stream = object_fields(
        "Цифровой поток",
        {
            "sample_rate_hz": number("Частота отсчётов", "Hz", exclusiveMinimum=0),
            "bits_per_sample": {"type": "integer", "title": "Бит на отсчёт", "const": 2, "default": 2},
            "streams": {"type": "integer", "title": "Число потоков", "minimum": 1},
            "representation": {
                "type": "string",
                "title": "Представление",
                "enum": ["real", "iq"],
                "x-enum-labels": {"real": "Вещественные отсчёты", "iq": "Комплексные I/Q"},
            },
            "band": {"type": "string", "title": "Группа записи", "minLength": 1},
            "group_fractions": fractions,
        },
        ("sample_rate_hz", "bits_per_sample", "streams", "representation", "group_fractions"),
    )
    instrument = object_fields(
        "Наблюдательный прибор",
        {
            "title": {"type": "string", "title": "Название прибора", "minLength": 1},
            "mount": object_fields(
                "Размещение на аппарате",
                {
                    "position_m": vector("Положение опорной точки", "m", 3, ["X", "Y", "Z"]),
                    "quaternion_wxyz": vector(
                        "Поворот осей прибора: w, x, y, z", "1", 4, ["w", "x", "y", "z"]
                    ),
                },
                ("position_m", "quaternion_wxyz"),
            ),
            "measurement_model": measurement_model_field(),
            "pointing_frame": {
                "type": "string", "title": "Оси наведения", "enum": ["primary", "mounted"],
                "x-enum-labels": {"primary": "Основной телескоп", "mounted": "Оси установленного прибора"},
            },
            "observation_contract": object_fields(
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
                                    "source_ref": {
                                        "type": "string",
                                        "title": "Источник или пояснение",
                                        "minLength": 1,
                                    },
                                    "kind": {
                                        "type": "string",
                                        "title": "Основание значений",
                                        "enum": ["user_assumption", "synthetic", "measurement", "project"],
                                        "x-enum-labels": {
                                            "user_assumption": "Допущение",
                                            "synthetic": "Учебные значения",
                                            "measurement": "Измерения",
                                            "project": "Проектные данные",
                                        },
                                    },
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
                ("roll_rad", "pointing_tolerance_rad", "partial_science_allowed", "instrument"),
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
        "source": {"type": "string", "title": "Источник параметров привода", "minLength": 1},
    }
    mounting = {
        "axis_drive": object_fields("Привод передатчика", drive, tuple(drive)),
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
    transmitter = object_fields(
        "Бортовой передатчик",
        {
            "title": {"type": "string", "title": "Название передатчика", "minLength": 1},
            "channel_id": {"type": "string", "title": "Канал", "enum": ["a", "b"]},
            "rate_bps": number("Полезная цифровая скорость", "bit/s", exclusiveMinimum=0),
            "additional_power_w": number("Дополнительная мощность команды", "W", minimum=0),
            "group_fractions": fractions,
            "capacity_source": {"type": "string", "title": "Источник значения скорости", "minLength": 1},
            "mount": object_fields("Крепление и пределы антенны", mounting, tuple(mounting)),
        },
        (
            "title",
            "channel_id",
            "rate_bps",
            "additional_power_w",
            "group_fractions",
            "capacity_source",
            "mount",
        ),
    )
    return {
        "system_instruments": named_map(
            "Приборы наблюдения", instrument, "Идентификатор прибора", "instrument"
        ),
        "system_transmitters": named_map("Передатчики", transmitter, "Идентификатор передатчика", "radio"),
    }
