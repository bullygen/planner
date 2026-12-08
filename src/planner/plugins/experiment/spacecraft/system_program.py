"""Наблюдения прибора на одном аппарате → штатные цели и физический SOAP-вход."""

import math
from copy import deepcopy

import numpy as np
from scipy.spatial.transform import Rotation

from planner.domain import Goals
from planner.errors import PlannerError
from planner.runtime.system_timing import request_windows
from planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal

CONFIGURATION_FIELDS = {
    "description",
    "receiver_bands",
    "sources",
    "soap_payload",
    "soap_timeout_s",
    "wheel_momentum_limits_nms",
    "resources",
    "eop",
    "orientation",
    "transition",
    "gds",
    "constraints",
    "planning_metrics",
    "objectives",
    "science",
    "system_instruments",
    "system_support_goal_ids",
    "system_transmitters",
    "module_parameters",
    "parameter_registry",
    "parameter_registry_binding",
    "concurrent_actions",
}


def instrument_definitions(intent):
    """Прочитать явно заданные приборы; корпус не становится прибором автоматически."""
    instruments = intent.scenario.config.get("system_instruments", {})
    if not isinstance(instruments, dict):
        raise PlannerError("SYSTEM_INSTRUMENT_INVALID", "Нужен словарь объявленных приборов")
    for name, item in instruments.items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(item, dict)
            or set(item) - {"measurement_model", "pointing_frame"} != {"title", "mount", "observation_contract"}
            or item.get("pointing_frame","primary") not in ("primary","mounted")
            or not isinstance(item["title"], str)
            or not item["title"].strip()
            or not isinstance(item["observation_contract"], dict)
        ):
            raise PlannerError("SYSTEM_INSTRUMENT_INVALID", "Нужны имя, размещение и контракт наблюдения")
        if item.get("measurement_model") is not None:
            from planner.plugins.science.instruments import validate_measurement_model
            validate_measurement_model(item["measurement_model"])
        mount = item["mount"]
        if not isinstance(mount, dict) or set(mount) != {"position_m", "quaternion_wxyz"}:
            raise PlannerError("SYSTEM_INSTRUMENT_INVALID", "Задайте положение и поворот прибора")
        for field, length in (("position_m", 3), ("quaternion_wxyz", 4)):
            values = mount[field]
            if (
                not isinstance(values, list)
                or len(values) != length
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)
            ):
                raise PlannerError("SYSTEM_INSTRUMENT_INVALID", "Размещение требует конечных векторов SI")
        if not math.isclose(math.hypot(*mount["quaternion_wxyz"]), 1.0, abs_tol=1e-8, rel_tol=0.0):
            raise PlannerError(
                "SYSTEM_INSTRUMENT_INVALID", "Поворот прибора задаётся единичным кватернионом wxyz"
            )
    return deepcopy(instruments)


def attach_observing_instrument(
    intent, *, instrument_id, title, position_m, quaternion_wxyz, observation_contract, measurement_model=None, pointing_frame="primary"
):
    """Вернуть новый вход с явным прибором; не изменять массу, геометрию или модель SOAP.

    Параметры корпуса должны уже описывать выбранную аппаратуру. Размещение
    сверяется с общей постановкой, оптическая ось прибора — его локальная X,
    опорная ось для задания крена — локальная Z.
    """
    result = intent.clone()
    values = instrument_definitions(result)
    if not isinstance(instrument_id, str) or not instrument_id.strip():
        raise PlannerError("SYSTEM_INSTRUMENT_INVALID", "Нужно непустое имя прибора")
    if instrument_id in values:
        raise PlannerError("SYSTEM_INSTRUMENT_DUPLICATE", "Прибор с таким ID уже объявлен")
    values[instrument_id] = {
        "title": title,
        "mount": {"position_m": deepcopy(position_m), "quaternion_wxyz": deepcopy(quaternion_wxyz)},
        "observation_contract": deepcopy(observation_contract),
        **({"measurement_model":deepcopy(measurement_model)} if measurement_model is not None else {}),
        **({"pointing_frame":pointing_frame} if pointing_frame!="primary" else {}),
    }
    result.scenario.config["system_instruments"] = values
    instrument_definitions(result)
    return result


def _mounted_orientation(source, item, mount):
    expected = item["mount"]
    rotation = Rotation.from_quat(expected["quaternion_wxyz"], scalar_first=True)
    actual_rotation = Rotation.from_quat(mount["quaternion_wxyz"], scalar_first=True)
    if mount["position_m"] != expected["position_m"] or not np.allclose(
        rotation.as_matrix(), actual_rotation.as_matrix(), rtol=0.0, atol=1e-10
    ):
        raise PlannerError(
            "SYSTEM_INSTRUMENT_MOUNT_MISMATCH", "Размещение не совпадает с закреплённым входом прибора"
        )
    if any(value != 0.0 for value in expected["position_m"]):
        raise PlannerError(
            "SYSTEM_INSTRUMENT_OFFSET_UNSUPPORTED",
            "Этот путь использует опорную точку аппарата; смещённому центру прибора нужна модель его положения",
        )
    axis, reference = rotation.apply([1.0, 0.0, 0.0]), rotation.apply([0.0, 0.0, 1.0])
    axes = {"telescope_axis_body": axis.tolist(), "reference_axis_body": reference.tolist()}
    if item.get("pointing_frame") == "mounted":
        # These axes constrain pointing of this instrument. The SOAP input still owns the
        # spacecraft orientation limits, telescope/shield geometry and body dynamics.
        return axes
    orientation = source.scenario.config.get("orientation", {})
    for key, vector in (("telescope_axis_body", axis), ("reference_axis_body", reference)):
        if key == "reference_axis_body" and key not in orientation:
            continue
        actual = orientation.get(key)
        if (
            not isinstance(actual, list)
            or len(actual) != 3
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in actual)
            or not np.allclose(actual, vector, rtol=0.0, atol=1e-10)
        ):
            raise PlannerError(
                "SYSTEM_INSTRUMENT_AXIS_MISMATCH", "Оси прибора расходятся с входом модели аппарата", axis=key
            )
    return axes


def prepare_spacecraft_program(source, context):
    """Создать новые point-наблюдения явного прибора по общей программе.

    Длительность задаёт пользователь на временной сетке физического входа.
    Передача, отдельные калибровки и смещённые центры требуют своих моделей
    связи; здесь они не заменяются независимыми либо упрощёнными действиями.
    """
    scene, system = source.scenario, context.system
    if scene.scenario == "svlbi" and "svlbi_receivers" in scene.config:
        from .array_program import prepare_array_program
        return prepare_array_program(source, context)
    if scene.scenario != "spacecraft":
        raise PlannerError(
            "SYSTEM_PROGRAM_UNAVAILABLE", "Этот перевод относится к одиночному телескопу spacecraft"
        )
    config = scene.config
    science = config.get('science')
    support_ids = config.get('system_support_goal_ids', [])
    if (not isinstance(support_ids, list) or any(not isinstance(key, str) or not key for key in support_ids)
            or len(set(support_ids)) != len(support_ids)):
        raise PlannerError("SYSTEM_PROGRAM_COVERAGE", "Укажите разные имена служебных действий физического входа")
    available = {goal.name: goal for goal in source.goals.get_items()}
    if any(key not in available or available[key].parameters.get("produces_observations") is not False for key in support_ids):
        raise PlannerError("SYSTEM_PROGRAM_COVERAGE", "Служебная цель должна существовать и не формировать измерения")
    # Each endpoint must survive projection onto this model.
    retained = set(support_ids) | {row['id'] for row in [*system['observations'], *system['transfers']]}
    def support_rule(rule):
        expr = rule.get('expression', {}) if isinstance(rule, dict) else {}
        return (rule.get('kind') == 'hard' and expr.get('kind') == 'precedence'
                and expr.get('before') in retained and expr.get('after') in retained)
    if (
        source.initial_schedule is not None
        or source.blocks
        or source.decisions
        or any(not support_rule(rule) for rule in config.get("constraints", []))
        or (science is not None and (not isinstance(science, dict) or science.get('failed_scans')))
        or set(config) - CONFIGURATION_FIELDS
    ):
        raise PlannerError(
            "SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED",
            "Предыдущие решения, правила и дополнительные настройки требуют явного перевода в общую программу",
        )
    instruments = instrument_definitions(source)
    native_bindings = {
        row["component_id"]: row["object_id"]
        for row in context.assignments
        if row["input_ref"] == context.input_ref
    }
    bodies = [key for key, value in native_bindings.items() if value == "spacecraft"]
    if len(bodies) != 1:
        raise PlannerError("SYSTEM_PROGRAM_BINDING_REQUIRED", "Нужен один явно назначенный корпус аппарата")
    orientations = {}
    from planner.plugins.experiment.spacecraft.system_transfers import transmitter_definitions, validate_transmitter_mount
    transmitters = transmitter_definitions(source)
    for mount in system["mounts"]:
        native = native_bindings.get(mount["instrument_id"], "")
        if native.startswith('transmitter:') and native[12:] in transmitters and mount['carrier_id'] == bodies[0]:
            validate_transmitter_mount(transmitters[native[12:]], mount)
            continue
        if (
            not native.startswith("instrument:")
            or native[11:] not in instruments
            or mount["carrier_id"] != bodies[0]
        ):
            raise PlannerError(
                "SYSTEM_PROGRAM_MOUNT_UNSUPPORTED", "Прибор должен принадлежать этому аппарату"
            )
        orientations[mount["instrument_id"]] = _mounted_orientation(source, instruments[native[11:]], mount)
    catalogue = {row["source_id"]: row for row in config["sources"]}
    goals = Goals(name="system-observations")
    for request in system["observations"]:
        if len(request["instrument_ids"]) != 1:
            raise PlannerError(
                "SYSTEM_PROGRAM_INSTRUMENT_COMBINATION",
                "Одному локальному наблюдению нужен один явно заданный контракт прибора",
            )
        component = request["instrument_ids"][0]
        native = context.object_id(component)
        if (
            not native.startswith("instrument:")
            or native[11:] not in instruments
            or component not in orientations
        ):
            raise PlannerError(
                "SYSTEM_PROGRAM_BINDING_REQUIRED", "Наблюдению нужен объявленный и размещённый прибор"
            )
        target = context.object_id(request["target_id"])
        if not target.startswith("source:") or target[7:] not in catalogue:
            raise PlannerError("SYSTEM_PROGRAM_BINDING_REQUIRED", "Цель должна входить в каталог аппарата")
        selected = deepcopy(catalogue[target[7:]])
        contract = deepcopy(instruments[native[11:]]["observation_contract"])
        for key in ('scientific_value', 'urgency'):
            if key in request:
                selected[key] = request[key]
        if 'partial_science_allowed' in request:
            contract['partial_science_allowed'] = request['partial_science_allowed']
        if (
            selected.get("mode") != "point"
            or contract.get("flag_is_calibration_needed")
            or contract.get("predicates")
        ):
            raise PlannerError(
                "SYSTEM_PROGRAM_OBSERVATION_UNSUPPORTED",
                "Нужен point без отдельных служебных целей и прежних правил",
            )
        goal = observation_goal(
            selected,
            duration_s=request["duration_s"],
            windows=request_windows(request),
            contract=contract,
            orientation=orientations[component],
            time_quantum_s=scene.time_quantum_s,
            sandbox=scene.sandbox,
        )
        goal.name = request["id"]
        if instruments[native[11:]].get("measurement_model") is not None:
            goal.parameters["instrument_ids"] = [native[11:]]
        goals.add(goal)
    from planner.plugins.experiment.spacecraft.system_transfers import prepare_transfers
    prepare_transfers(source, context, goals)
    for key in support_ids:
        if key in goals.items:
            raise PlannerError("SYSTEM_PROGRAM_COVERAGE", "Имя служебной цели уже занято в новой программе", goal=key)
        goals.add(available[key].clone())
    result = source.clone()
    result.goals, result.decisions, result.blocks, result.initial_schedule = goals, {}, [], None
    return context.result(result, support_goals=support_ids)
