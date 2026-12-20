"""Поля существующего Python-контракта SoapAdapter, без учебных чисел."""

from planner.plugins.experiment.forms.inputs import (
    array, enum_field, number, object_fields, required_group, string_field, vector_fields,
)


def grouped_elements(title, item, *, minimum=0):
    """Служебное count вычисляется из явно заданных элементов."""
    return required_group(title, {"parameters": array("Элементы", item, minimum)})


def soap_fields():
    """Орбита/корпус, поверхности и приводы из payload.py внешнего адаптера."""
    surface_fields = {
        "position": vector_fields("Положение центра поверхности", ["X", "Y", "Z"], "m"),
        "normal": vector_fields("Единичная нормаль поверхности", ["X", "Y", "Z"], "1"),
        "area": number("Площадь", "m2", exclusiveMinimum=0),
        "reflectivity": number("Коэффициент отражения", "1", minimum=0, maximum=1),
        "specularity": number("Доля зеркального отражения", "1", minimum=0, maximum=1),
    }
    surface = required_group("Поверхность", surface_fields)
    panel = object_fields(
        "Солнечная панель",
        {**surface_fields, "rai": {"type": "integer", "title": "Обозначение оси панели в модели SOAP"}},
        tuple(surface_fields),
    )
    wheels_fields = {
        "location": vector_fields("Положение блока", ["X", "Y", "Z"], "m"),
        "angles": vector_fields("Углы установки пирамиды", 2, "deg"),
        "inertia": vector_fields("Главные моменты инерции ротора", ["Iₓ", "Iᵧ", "I_z"], "kg m2"),
        "mass": number("Масса ротора", "kg", exclusiveMinimum=0),
        "initial_speed": vector_fields("Начальные скорости четырёх маховиков", 4, "rad/s"),
        "speed_limit": number("Предел скорости вращения", "rad/s", exclusiveMinimum=0),
        "pyramid_apex": string_field("Обозначение вершины пирамиды SOAP"),
        "dump_speed": number("Скорость изменения момента при разгрузке", "N m", exclusiveMinimum=0),
        "acc_speed": number("Скорость изменения момента при разгоне", "N m", exclusiveMinimum=0),
    }
    wheel = required_group("Блок из четырёх маховиков", wheels_fields)
    thruster_fields = {
        "position": vector_fields("Положение двигателя", ["X", "Y", "Z"], "m"),
        "effective_exhaust_velocity_body_m_s": vector_fields(
            "Эффективная скорость истечения в системе корпуса", ["X", "Y", "Z"], "m/s"
        ),
        "propellant_mass_kg": number("Масса рабочего тела", "kg", minimum=0),
        "max_thrust_n": number("Предельная тяга", "N", exclusiveMinimum=0),
    }
    force_labels = {
        "gravity_force": "Гравитационная сила Земли",
        "outer_gravity": "Притяжение внешних тел",
        "solar_pressure_force": "Сила солнечного давления",
        "gravity_torque": "Гравитационный момент",
        "solar_pressure_torque": "Момент солнечного давления",
        "magnetic_torque": "Магнитный момент",
    }
    return object_fields(
        "Модель движения SoapAdapter",
        {
            "simulation": required_group(
                "Численный расчёт",
                {
                    "step": number("Шаг интегрирования", "s", exclusiveMinimum=0),
                    "output_step": number("Шаг выходной телеметрии", "s", exclusiveMinimum=0),
                },
            ),
            "spacecraft": required_group(
                "Начальное состояние и корпус",
                {
                    "state_vector": vector_fields(
                        "Геоцентрическое положение и скорость",
                        ["X", "Y", "Z", "Vₓ", "Vᵧ", "V_z"],
                        ["km"] * 3 + ["km/s"] * 3,
                    ),
                    "quaternion": vector_fields("Поворот корпуса: w, x, y, z", ["w", "x", "y", "z"], "1"),
                    "angular_velocity": vector_fields("Угловая скорость корпуса", ["X", "Y", "Z"], "rad/s"),
                    "inertia_tensor": vector_fields(
                        "Главные моменты инерции корпуса", ["Iₓ", "Iᵧ", "I_z"], "kg m2"
                    ),
                    "mass": number("Масса корпуса", "kg", exclusiveMinimum=0),
                },
            ),
            "geometry": object_fields(
                "Геометрия поверхностей",
                {
                    "polygons": grouped_elements("Плоские элементы корпуса", surface),
                    "solar_panels": grouped_elements("Солнечные панели", panel),
                },
            ),
            "control_systems": object_fields(
                "Управление ориентацией",
                {
                    "reaction_wheels": grouped_elements("Маховики", wheel, minimum=1),
                    "pulse_engines": grouped_elements(
                        "Импульсные двигатели",
                        required_group("Двигатель", thruster_fields),
                    ),
                    "control_order": required_group(
                        "Порядок средств управления",
                        {
                            key: enum_field(
                                title,
                                {
                                    "0": "Не использовать",
                                    "r": "Маховики",
                                    "g": "Гиростаты",
                                    "m": "Магнитные средства",
                                },
                            )
                            for key, title in (("first", "Основное средство"), ("second", "Второе средство"))
                        },
                    ),
                },
                ("reaction_wheels", "control_order"),
            ),
            "forces": required_group(
                "Учитываемые силы и моменты",
                {key: {"type": "boolean", "title": title} for key, title in force_labels.items()},
            ),
        },
        ("simulation", "spacecraft", "control_systems", "forces"),
    )


def orientation_fields():
    face = required_group(
        "Граница освещения поверхности",
        {
            "name": string_field("Название поверхности"),
            "body": {"type": "string", "title": "Небесное тело", "enum": ["Sun", "Earth", "Moon"]},
            "normal_body": vector_fields("Нормаль в системе корпуса", 3, "1"),
            "minimum_incidence_angle_deg": number(
                "Минимальный угол к направлению на тело", "deg", minimum=0, maximum=180
            ),
        },
    )
    return required_group(
        "Оси наблюдений и ограничения ориентации",
        {
            "frame": {"const": "geometric_ICRF", "x-hidden": True},
            "ephemeris": {"const": "astropy_builtin", "x-hidden": True},
            "telescope_axis_body": vector_fields("Оптическая ось в системе корпуса", 3, "1"),
            "reference_axis_body": vector_fields("Опорная ось крена в системе корпуса", 3, "1"),
            "max_anti_body_angle_deg": required_group(
                "Предельный угол от направления, противоположного телу",
                {
                    key: number(title, "deg", minimum=0, maximum=180)
                    for key, title in (("Sun", "Солнце"), ("Earth", "Земля"), ("Moon", "Луна"))
                },
            ),
            "shield_face_constraints": array("Поверхности экрана", face),
            "safety_buffer_deg": number("Угловой запас", "deg", minimum=0),
        },
    )
