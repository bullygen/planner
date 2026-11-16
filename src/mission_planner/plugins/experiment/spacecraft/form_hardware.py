"""Поля существующего Python-контракта SoapAdapter, без учебных чисел."""

from mission_planner.plugins.experiment.input_forms import number, object_fields, vector_fields


def vector(title, unit, size, labels=None):
    """Фиксированный физический вектор с общей единицей и подписями компонент."""
    return vector_fields(title, labels or [f"Компонента {i + 1}" for i in range(size)], unit)


def array(title, items, minimum=0, **extra):
    """Список однотипных элементов, который пользователь заполняет явно."""
    return {"type": "array", "title": title, "items": items, "minItems": minimum, **extra}


def grouped_elements(title, item, *, minimum=0):
    """Служебное count вычисляется из явно заданных элементов."""
    return object_fields(title, {"parameters": array("Элементы", item, minimum)}, ("parameters",))


def soap_fields():
    """Орбита/корпус, поверхности и приводы из payload.py внешнего адаптера."""
    surface_fields = {
        "position": vector("Положение центра поверхности", "m", 3, ["X", "Y", "Z"]),
        "normal": vector("Единичная нормаль поверхности", "1", 3, ["X", "Y", "Z"]),
        "area": number("Площадь", "m2", exclusiveMinimum=0),
        "reflectivity": number("Коэффициент отражения", "1", minimum=0, maximum=1),
        "specularity": number("Доля зеркального отражения", "1", minimum=0, maximum=1),
    }
    surface = object_fields("Поверхность", surface_fields, tuple(surface_fields))
    panel = object_fields(
        "Солнечная панель",
        {**surface_fields, "rai": {"type": "integer", "title": "Обозначение оси панели в модели SOAP"}},
        tuple(surface_fields),
    )
    wheels_fields = {
        "location": vector("Положение блока", "m", 3, ["X", "Y", "Z"]),
        "angles": vector("Углы установки пирамиды", "deg", 2),
        "inertia": vector("Главные моменты инерции ротора", "kg m2", 3, ["Iₓ", "Iᵧ", "I_z"]),
        "mass": number("Масса ротора", "kg", exclusiveMinimum=0),
        "initial_speed": vector("Начальные скорости четырёх маховиков", "rad/s", 4),
        "speed_limit": number("Предел скорости вращения", "rad/s", exclusiveMinimum=0),
        "pyramid_apex": {"type": "string", "title": "Обозначение вершины пирамиды SOAP", "minLength": 1},
        "dump_speed": number("Скорость изменения момента при разгрузке", "N m", exclusiveMinimum=0),
        "acc_speed": number("Скорость изменения момента при разгоне", "N m", exclusiveMinimum=0),
    }
    wheel = object_fields("Блок из четырёх маховиков", wheels_fields, tuple(wheels_fields))
    thruster_fields = {
        "position": vector("Положение двигателя", "m", 3, ["X", "Y", "Z"]),
        "effective_exhaust_velocity_body_m_s": vector(
            "Эффективная скорость истечения в системе корпуса", "m/s", 3, ["X", "Y", "Z"]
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
            "simulation": object_fields(
                "Численный расчёт",
                {
                    "step": number("Шаг интегрирования", "s", exclusiveMinimum=0),
                    "output_step": number("Шаг выходной телеметрии", "s", exclusiveMinimum=0),
                },
                ("step", "output_step"),
            ),
            "spacecraft": object_fields(
                "Начальное состояние и корпус",
                {
                    "state_vector": vector_fields(
                        "Геоцентрическое положение и скорость",
                        ["X", "Y", "Z", "Vₓ", "Vᵧ", "V_z"],
                        ["km"] * 3 + ["km/s"] * 3,
                    ),
                    "quaternion": vector("Поворот корпуса: w, x, y, z", "1", 4, ["w", "x", "y", "z"]),
                    "angular_velocity": vector("Угловая скорость корпуса", "rad/s", 3, ["X", "Y", "Z"]),
                    "inertia_tensor": vector(
                        "Главные моменты инерции корпуса", "kg m2", 3, ["Iₓ", "Iᵧ", "I_z"]
                    ),
                    "mass": number("Масса корпуса", "kg", exclusiveMinimum=0),
                },
                ("state_vector", "quaternion", "angular_velocity", "inertia_tensor", "mass"),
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
                        object_fields("Двигатель", thruster_fields, tuple(thruster_fields)),
                    ),
                    "control_order": object_fields(
                        "Порядок средств управления",
                        {
                            key: {
                                "type": "string",
                                "title": title,
                                "enum": ["0", "r", "g", "m"],
                                "x-enum-labels": {
                                    "0": "Не использовать",
                                    "r": "Маховики",
                                    "g": "Гиростаты",
                                    "m": "Магнитные средства",
                                },
                            }
                            for key, title in (("first", "Основное средство"), ("second", "Второе средство"))
                        },
                        ("first", "second"),
                    ),
                },
                ("reaction_wheels", "control_order"),
            ),
            "forces": object_fields(
                "Учитываемые силы и моменты",
                {key: {"type": "boolean", "title": title} for key, title in force_labels.items()},
                tuple(force_labels),
            ),
        },
        ("simulation", "spacecraft", "control_systems", "forces"),
    )


def orientation_fields():
    face = object_fields(
        "Граница освещения поверхности",
        {
            "name": {"type": "string", "title": "Название поверхности", "minLength": 1},
            "body": {"type": "string", "title": "Небесное тело", "enum": ["Sun", "Earth", "Moon"]},
            "normal_body": vector("Нормаль в системе корпуса", "1", 3),
            "minimum_incidence_angle_deg": number(
                "Минимальный угол к направлению на тело", "deg", minimum=0, maximum=180
            ),
        },
        ("name", "body", "normal_body", "minimum_incidence_angle_deg"),
    )
    return object_fields(
        "Оси наблюдений и ограничения ориентации",
        {
            "frame": {"const": "geometric_ICRF", "x-hidden": True},
            "ephemeris": {"const": "astropy_builtin", "x-hidden": True},
            "telescope_axis_body": vector("Оптическая ось в системе корпуса", "1", 3),
            "reference_axis_body": vector("Опорная ось крена в системе корпуса", "1", 3),
            "max_anti_body_angle_deg": object_fields(
                "Предельный угол от направления, противоположного телу",
                {
                    key: number(title, "deg", minimum=0, maximum=180)
                    for key, title in (("Sun", "Солнце"), ("Earth", "Земля"), ("Moon", "Луна"))
                },
                ("Sun", "Earth", "Moon"),
            ),
            "shield_face_constraints": array("Поверхности экрана", face),
            "safety_buffer_deg": number("Угловой запас", "deg", minimum=0),
        },
        (
            "frame",
            "ephemeris",
            "telescope_axis_body",
            "reference_axis_body",
            "max_anti_body_angle_deg",
            "shield_face_constraints",
            "safety_buffer_deg",
        ),
    )
