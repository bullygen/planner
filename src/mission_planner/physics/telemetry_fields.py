"""Единицы публичных полей L3, отдельно для antennaarray и spacecraft/SVLBI.

Общий контракт отчёта и GUI; неизвестным полям единицы не назначаются.
"""

import re

# L3 antennaarray: геометрия/кинематика станций; ресурсов КА здесь нет.
ANTENNA_FIELDS = {
    "az_deg": ("Азимут в конце скана", "°"),
    "el_deg": ("Высота в конце скана", "°"),
    "az_velocity_deg_s": ("Скорость по азимуту в конце скана", "°/с"),
    "el_velocity_deg_s": ("Скорость по высоте в конце скана", "°/с"),
    "elevation_margin_deg": ("Минимальный запас над горизонтом за скан", "°"),
    "slew_duration_s": ("Длительность перенаведения", "с"),
    "cumulative_slew_deg": ("Накопленный путь перенаведений", "°"),
    "long_slew_count": ("Завершённые длинные перенаведения", "1"),
}

# L3 spacecraft/svlbi: явные поля SOAP и ресурсной модели КА.
SPACECRAFT_FIELDS = {
    "battery_charge_ah": ("Заряд АКБ", "А·ч"),
    "battery_reserve_margin_ah": ("Запас заряда над резервом", "А·ч"),
    "storage_used_bytes": ("Занято по группам памяти", "байт"),
    "memory_free_bytes": ("Свободная память суммарно", "байт"),
    "sent_bytes": ("Передано за интервал по группам памяти", "байт"),
    "downlink_a_bytes": ("Передано БРТК A за интервал", "байт"),
    "downlink_b_bytes": ("Передано БРТК B за интервал", "байт"),
    "formatter_power_w": ("Мощность форматтера", "Вт"),
    "load_w": ("Потребляемая мощность", "Вт"),
    "load_current_a": ("Ток нагрузки на шине", "А"),
    "solar_w": ("Мощность солнечных батарей", "Вт"),
    "temperature_k": ("Температура тепловой модели", "К"),
    "propellant_kg": ("Остаток топлива", "кг"),
    "mass_kg": ("Масса КА", "кг"),
    "propellant_used_kg": ("Накопленный native расход топлива", "кг"),
    "delta_v_total_m_s": ("Сумма модулей приращений скорости от тяги", "м/с"),
    **{f"delta_v_{a}_m_s": (f"Накопленное приращение скорости ICRF: {a}", "м/с") for a in "xyz"},
    "curtailed_energy_j": ("Не принятая АКБ энергия за интервал", "Дж"),
    "angular_rate_margin_rad_s": ("Запас по угловой скорости", "рад/с"),
    "pointing_error_rad": ("Ошибка наведения", "рад"),
    **{f"omega_{a}": (f"Угловая скорость {a}", "рад/с") for a in "xyz"},
    **{f"coord_{a}": (f"Координата {a}", "км") for a in "xyz"},
    **{f"vel_{a}": (f"Скорость {a}", "км/с") for a in "xyz"},
    **{f"torque_{a}": (f"Внешний момент сил {a}", "Н·м") for a in "xyz"},
    **{f"rw_{a}": (f"Суммарный момент маховиков по оси {a}", "Н·м·с") for a in "xyz"},
    **{f"ang_{a}": (f"Момент количества движения КА по оси {a}", "Н·м·с") for a in "xyz"},
    **{f"center_of_pressure_{a}": (f"Центр давления света: {a}", "м") for a in "xyz"},
    **{f"quat_{a}": (f"Компонента кватерниона {a}", "1") for a in "wxyz"},
    **{f"anti_{body}_margin_deg": (f"Запас угла: {label}", "°")
       for body, label in (("earth", "анти-Земля"), ("sun", "анти-Солнце"), ("moon", "анти-Луна"))},
}


def is_wheel_margin(field):
    """Поле запаса отдельного ротора L3 КА; число роторов задаёт модель."""
    return re.fullmatch(r"wheel_[1-9][0-9]*_margin_nms", field) is not None


def spacecraft_field(field):
    """Имя и единица поля КА, включая любое число маховиков и сопел SOAP."""
    if field in SPACECRAFT_FIELDS:
        return SPACECRAFT_FIELDS[field]
    if is_wheel_margin(field):
        return f"Запас момента маховика {field.split('_')[1]}", "Н·м·с"
    if re.fullmatch(r"rw_[1-9][0-9]*", field):
        return f"Момент маховика {field[3:]}", "Н·м·с"
    if field.startswith("thr_") and field[4:].isdigit():
        return f"Расход сопла {field[4:]} за последний шаг", "кг"
    return None
