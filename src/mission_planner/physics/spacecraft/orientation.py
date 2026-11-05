"""Геометрические ограничения телескопа, асимметричного экрана и ВИРК-М."""

import math
from numbers import Real

import erfa
import numpy as np
from astropy.coordinates import get_body_barycentric
from scipy.spatial.transform import Rotation

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import earth_matrix
from mission_planner.physics.astrometry.geometry import earth_matrices
from mission_planner.physics.astrometry.geometry import times
from mission_planner.physics.astrometry.geometry import times_array


def normalized(vector):
    """Единичный трёхмерный вектор с проверкой конечности."""
    value = np.asarray(vector, dtype=float)
    if value.shape != (3,) or not np.isfinite(value).all() or not np.any(value):
        raise PlannerError("VECTOR_INVALID", "Ожидается конечный ненулевой 3-вектор")
    scaled = value / np.max(np.abs(value))
    return scaled / np.linalg.norm(scaled)


def validate_orientation_configuration(configuration):
    """Проверить физические пределы до сравнения margins; NaN не означает допуск.

    Три небесных тела обязательны. Политика подтверждения аппаратной геометрии
    задаётся плагином КА, а эта функция проверяет геометрический контракт.
    """
    def angle(value):
        return isinstance(value, Real) and not isinstance(value, (bool, np.bool_)) and math.isfinite(value) and 0 <= value <= 180

    try:
        normalized(configuration["telescope_axis_body"])
        limits = configuration["max_anti_body_angle_deg"]
        faces = configuration["shield_face_constraints"]
        if set(limits) != {"Sun", "Earth", "Moon"} or not all(angle(value) for value in limits.values()):
            raise ValueError("body angle limits")
        if not angle(configuration["safety_buffer_deg"]) or not isinstance(faces, list):
            raise ValueError("buffer or shield faces")
        names = set()
        for face in faces:
            if (not isinstance(face["name"], str) or not face["name"] or face["name"] in names
                    or face["body"] not in limits or not angle(face["minimum_incidence_angle_deg"])):
                raise ValueError("shield face")
            normalized(face["normal_body"])
            names.add(face["name"])
    except (KeyError, TypeError, ValueError, PlannerError) as error:
        raise PlannerError("ORIENTATION_INPUT_INVALID", "Нужны конечные углы 0–180°, три тела, ненулевые оси и разные имена граней") from error


def attitude_for_target(direction, telescope_axis_body, reference_axis_body, roll_rad):
    """Задать quaternion body→небесные оси входного луча, включая roll."""
    if not isinstance(roll_rad, Real) or isinstance(roll_rad, (bool, np.bool_)) or not math.isfinite(roll_rad):
        raise PlannerError("AXES_INVALID", "Roll должен быть конечным углом в радианах")
    target, axis = normalized(direction), normalized(telescope_axis_body)
    reference = normalized(reference_axis_body)
    if abs(reference @ axis) > 1e-10:
        raise PlannerError("AXES_INVALID", "Reference axis должна быть ортогональна telescope axis")
    # Плоскость roll=0 задаётся небесным севером, с явным полярным fallback по x.
    pole = np.array([0., 0., 1.]) if abs(target[2]) < 1 - 1e-10 else np.array([1., 0., 0.])
    sky_reference = normalized(pole - target * (pole @ target))
    sky_reference = Rotation.from_rotvec(target * roll_rad).apply(sky_reference)
    body_basis = np.column_stack([axis, reference, np.cross(axis, reference)])
    sky_basis = np.column_stack([target, sky_reference, np.cross(target, sky_reference)])
    return Rotation.from_matrix(sky_basis @ body_basis.T).as_quat(scalar_first=True).tolist()


def roll_attitudes(quaternions_wxyz, telescope_axis_body, delta_rad, body_rate=None):
    """Q'(t)=Q(t)R_axis(delta), omega'_body=R_axis(delta)^-1 omega_body.

    Правое умножение сохраняет Q(t) axis во всех точках траектории. Оно не
    сохраняет ориентацию экрана или динамику инерционного тела; их считает L3.
    Композиция: SciPy Rotation.__mul__; переход omega между осями:
    Modern Robotics §3.2.2 (ссылки в руководстве ORIENTATION).
    """
    quaternions = np.asarray(quaternions_wxyz, dtype=float)
    if (quaternions.shape[-1:] != (4,) or quaternions.ndim not in (1, 2)
            or not np.isfinite(quaternions).all()
            or not np.allclose(np.linalg.norm(quaternions, axis=-1), 1., atol=1e-8, rtol=0)
            or not isinstance(delta_rad, Real) or isinstance(delta_rad, (bool, np.bool_))
            or not math.isfinite(delta_rad)):
        raise PlannerError('ROLL_INPUT_INVALID', 'Нужны единичные кватернионы и конечный угол roll')
    rotation = Rotation.from_rotvec(normalized(telescope_axis_body) * delta_rad)
    result = (Rotation.from_quat(quaternions, scalar_first=True) * rotation).as_quat(scalar_first=True).tolist()
    rate = None
    if body_rate is not None:
        value = np.asarray(body_rate, dtype=float)
        if value.shape != (3,) or not np.isfinite(value).all():
            raise PlannerError('ROLL_INPUT_INVALID', 'Угловая скорость должна быть конечным 3-вектором корпуса')
        rate = rotation.inv().apply(value).tolist()
    return result, rate


def orientation_margins(quaternion_wxyz, spacecraft_icrf_m, epoch_utc, offset_s, configuration, *, dut1_s):
    """Геометрические углы в ICRF axes; векторы тел на одну эпоху, без light time.

Соответствует геометрическому назначению SPICE spkezr(...,'J2000','NONE',...).
Это clearance тел/экрана, не apparent direction для интерферометрического
измерения. Astropy builtin ephemeris имеет отдельную область точности.
"""
    validate_orientation_configuration(configuration)
    rotation = Rotation.from_quat(quaternion_wxyz, scalar_first=True)
    telescope = rotation.apply(normalized(configuration["telescope_axis_body"]))
    spacecraft = np.asarray(spacecraft_icrf_m, dtype=float)
    instant = times(epoch_utc, offset_s, dut1_s)
    earth = get_body_barycentric("earth", instant, ephemeris="builtin")
    directions = {"Earth": normalized(-spacecraft)}
    for body in ("Sun", "Moon"):
        geocentric = (get_body_barycentric(body.lower(), instant, ephemeris="builtin") - earth).xyz.to_value("m")
        directions[body] = normalized(geocentric - spacecraft)
    margins = {}
    for body, direction in directions.items():
        angle = math.degrees(math.acos(float(np.clip(telescope @ -direction, -1, 1))))
        margins[f"anti_{body.lower()}_margin_deg"] = configuration["max_anti_body_angle_deg"][body] - angle - configuration["safety_buffer_deg"]
    for constraint in configuration["shield_face_constraints"]:
        normal = rotation.apply(normalized(constraint["normal_body"]))
        angle = math.degrees(math.acos(float(np.clip(normal @ directions[constraint["body"]], -1, 1))))
        margins[f"shield_{constraint['name']}_margin_deg"] = angle - constraint["minimum_incidence_angle_deg"] - configuration["safety_buffer_deg"]
    return margins


def _normalized_rows(vectors):
    """Нормировать каждый геометрический луч; нулевая/нечисловая строка — ошибка."""
    values = np.asarray(vectors, dtype=float)
    if values.ndim != 2 or values.shape[1] != 3 or not np.isfinite(values).all():
        raise PlannerError("VECTOR_INVALID", "Ожидается конечный массив 3-векторов")
    scales = np.max(np.abs(values), axis=1)
    if np.any(scales <= 0):
        raise PlannerError("VECTOR_INVALID", "Нулевой луч не определяет геометрию")
    scaled = values / scales[:, None]
    return scaled / np.linalg.norm(scaled, axis=1)[:, None]


def orientation_margins_batch(quaternions_wxyz, spacecraft_icrf_m, epoch_utc, offsets_s, configuration, *, dut1_s):
    """Те же углы, что orientation_margins, для всех строк пакета.

    Astropy вычисляет builtin эфемериды для массива Time. Интерполяции между
    выбранными опорными точками здесь нет; число выходов равно числу входов.
    Граница точности модели и отсутствие light-time остаются прежними.
    """
    validate_orientation_configuration(configuration)
    positions, quaternions = np.asarray(spacecraft_icrf_m, dtype=float), np.asarray(quaternions_wxyz, dtype=float)
    offsets = np.asarray(offsets_s, dtype=float)
    if offsets.ndim != 1 or positions.shape != (len(offsets), 3) or quaternions.shape != (len(offsets), 4) or not len(offsets):
        raise PlannerError("GEOMETRY_INPUT_INVALID", "Положения, ориентации и времена должны иметь одинаковое число строк")
    rotation = Rotation.from_quat(quaternions, scalar_first=True)
    telescope = rotation.apply(normalized(configuration["telescope_axis_body"]))
    instant = times_array(epoch_utc, offsets, dut1_s)
    earth = get_body_barycentric("earth", instant, ephemeris="builtin")
    directions = {"Earth": _normalized_rows(-positions)}
    for body in ("Sun", "Moon"):
        geocentric = (get_body_barycentric(body.lower(), instant, ephemeris="builtin") - earth).xyz.to_value("m").T
        directions[body] = _normalized_rows(geocentric - positions)
    margins = {}
    for body, direction in directions.items():
        cosine = np.einsum("ij,ij->i", telescope, -direction)
        angle = np.degrees(np.arccos(np.clip(cosine, -1., 1.)))
        margins[f"anti_{body.lower()}_margin_deg"] = configuration["max_anti_body_angle_deg"][body] - angle - configuration["safety_buffer_deg"]
    for constraint in configuration["shield_face_constraints"]:
        normal = rotation.apply(normalized(constraint["normal_body"]))
        cosine = np.einsum("ij,ij->i", normal, directions[constraint["body"]])
        angle = np.degrees(np.arccos(np.clip(cosine, -1., 1.)))
        margins[f"shield_{constraint['name']}_margin_deg"] = angle - constraint["minimum_incidence_angle_deg"] - configuration["safety_buffer_deg"]
    return margins


def validate_virk_configuration(configuration):
    """Предел 0.25 deg/s относится к направлению луча, не к отдельным осям."""
    def finite(value):
        return isinstance(value, Real) and not isinstance(value, (bool, np.bool_)) and math.isfinite(value)

    try:
        mount = np.asarray(configuration["mount_to_body_matrix"], dtype=float)
        if (mount.shape != (3, 3) or not np.isfinite(mount).all()
                or not np.allclose(mount.T @ mount, np.eye(3), atol=1e-10, rtol=0) or np.linalg.det(mount) < 0):
            raise ValueError("SO(3)")
        for key in ("az_limits_deg", "el_limits_deg"):
            values = configuration[key]
            if len(values) != 2 or not all(finite(v) for v in values) or values[0] >= values[1]:
                raise ValueError(key)
        minimum = configuration["ground_min_elevation_deg"]
        if not finite(minimum) or not -90 <= minimum <= 90:
            raise ValueError("ground elevation")
        for key in ("beam_deg", "attitude_knowledge_deg", "rate_knowledge_deg_s"):
            if not finite(configuration[key]) or configuration[key] < 0:
                raise ValueError(key)
        rate = configuration.get("max_direction_rate_deg_s", .25)
        if not finite(rate) or rate <= 0 or not 0 < configuration["beam_deg"] <= 180:
            raise ValueError("beam or direction rate")
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("VIRK_CONFIGURATION_INVALID", "Нужны SO(3) mounting, конечные упорядоченные пределы и положительная скорость направления ВИРК-М") from error
    return mount, float(rate)


def direction_rate_lower_bound(direction_before, direction_after, duration_s):
    """Нижняя граница средней скорости луча, deg/s: geodesic angle / dt.

    θ=atan2(|u×v|, u·v), θ ≤ integral |du/dt| dt. Не подтверждает
    мгновенную скорость между отсчётами, ускорения или выбор ветви механики.
    """
    if not isinstance(duration_s, Real) or isinstance(duration_s, (bool, np.bool_)) or not math.isfinite(duration_s) or duration_s <= 0:
        raise PlannerError("DIRECTION_RATE_INPUT_INVALID", "Интервал скорости должен быть конечным и положительным")
    before, after = normalized(direction_before), normalized(direction_after)
    angle = math.atan2(float(np.linalg.norm(np.cross(before, after))), float(before @ after))
    return math.degrees(angle) / duration_s


def virk_geometry_batch(quaternions_wxyz, spacecraft_gcrs_m, station_ecef_m, epoch_utc, offsets_s, eop, configuration):
    """Пакет той же геометрии ВИРК-М, с WGS84 горизонтом; dynamics остаётся unknown."""
    positions, quaternions = np.asarray(spacecraft_gcrs_m, dtype=float), np.asarray(quaternions_wxyz, dtype=float)
    offsets = np.asarray(offsets_s, dtype=float)
    if offsets.ndim != 1 or positions.shape != (len(offsets), 3) or quaternions.shape != (len(offsets), 4) or not len(offsets):
        raise PlannerError("GEOMETRY_INPUT_INVALID", "Положения, ориентации и времена должны иметь одинаковое число строк")
    matrices = earth_matrices(epoch_utc, offsets, *eop)
    station_ecef = np.asarray(station_ecef_m, dtype=float)
    station = np.einsum("nji,j->ni", matrices, station_ecef)
    direction = _normalized_rows(station - positions)
    rotation = Rotation.from_quat(quaternions, scalar_first=True)
    mount, rate_limit = validate_virk_configuration(configuration)
    ray = rotation.inv().apply(direction) @ mount
    azimuth = np.degrees(np.arctan2(ray[:, 1], ray[:, 0]))
    elevation = np.degrees(np.arcsin(np.clip(ray[:, 2], -1., 1.)))
    lon, lat, _ = erfa.gc2gd(1, station_ecef)
    up_ecef = np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)])
    up = np.einsum("nji,j->ni", matrices, up_ecef)
    ground = np.degrees(np.arcsin(np.clip(np.einsum("ij,ij->i", up, -direction), -1., 1.)))
    results = []
    for azimuth_i, elevation_i, ground_i, ray_i in zip(azimuth, elevation, ground, ray):
        azimuth_i, elevation_i = float(azimuth_i), float(elevation_i)
        alternatives = [(azimuth_i + 360 * k, elevation_i) for k in (-1, 0, 1)]
        alternatives += [(azimuth_i + 180 + 360 * k, 180 - elevation_i) for k in (-1, 0, 1)]
        legal = [(az, el) for az, el in alternatives if configuration["az_limits_deg"][0] <= az <= configuration["az_limits_deg"][1]
                 and configuration["el_limits_deg"][0] <= el <= configuration["el_limits_deg"][1]]
        results.append({"mount_solutions_deg": legal, "mechanically_visible": bool(legal),
            "direction_mount": ray_i.tolist(), "max_direction_rate_deg_s": rate_limit,
            "radio_visible": bool(ground_i >= configuration["ground_min_elevation_deg"]),
            "ground_elevation_deg": float(ground_i), "dynamic_status": "unknown_dynamic_margin",
            "beam_deg": configuration["beam_deg"], "attitude_knowledge_deg": configuration["attitude_knowledge_deg"],
            "rate_knowledge_deg_s": configuration["rate_knowledge_deg_s"]})
    return results


def virk_geometry(quaternion_wxyz, spacecraft_gcrs_m, station_ecef_m, epoch_utc, offset_s,
                  eop, configuration):
    """Line-of-sight в mounting frame; давление/момент привода не выводятся из beamwidth."""
    station = earth_matrix(epoch_utc, offset_s, *eop).T @ np.asarray(station_ecef_m)
    direction = normalized(station - np.asarray(spacecraft_gcrs_m))
    rotation = Rotation.from_quat(quaternion_wxyz, scalar_first=True)
    mount, rate_limit = validate_virk_configuration(configuration)
    ray = mount.T @ rotation.inv().apply(direction)
    azimuth, elevation = math.degrees(math.atan2(ray[1], ray[0])), math.degrees(math.asin(np.clip(ray[2], -1, 1)))
    alternatives = [(azimuth + 360 * k, elevation) for k in (-1, 0, 1)]
    alternatives += [(azimuth + 180 + 360 * k, 180 - elevation) for k in (-1, 0, 1)]
    legal = [(az, el) for az, el in alternatives if configuration["az_limits_deg"][0] <= az <= configuration["az_limits_deg"][1]
             and configuration["el_limits_deg"][0] <= el <= configuration["el_limits_deg"][1]]
    # Нормаль геодезического WGS84 горизонта не совпадает с радиусом Земли.
    lon, lat, _ = erfa.gc2gd(1, np.asarray(station_ecef_m, dtype=float))
    up_ecef = np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)])
    up = earth_matrix(epoch_utc, offset_s, *eop).T @ up_ecef
    elevation = math.degrees(math.asin(float(np.clip(up @ -direction, -1., 1.))))
    radio_visible = elevation >= configuration["ground_min_elevation_deg"]
    return {"mount_solutions_deg": legal, "mechanically_visible": bool(legal), "radio_visible": radio_visible,
            "direction_mount": ray.tolist(), "max_direction_rate_deg_s": rate_limit,
            "ground_elevation_deg": elevation, "dynamic_status": "unknown_dynamic_margin",
            "beam_deg": configuration["beam_deg"], "attitude_knowledge_deg": configuration["attitude_knowledge_deg"],
            "rate_knowledge_deg_s": configuration["rate_knowledge_deg_s"]}
