"""Build a Single Dish observation goal without starting a scheduler."""

import math
from copy import deepcopy

from planner.domain import Action, ObservationGoal
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import unit_direction
from planner.physics.spacecraft.orientation import attitude_for_target
from planner.physics.spacecraft.sky_field import POSITION_ANGLE_FRAME
from planner.physics.spacecraft.sky_field import field_axis_body
from planner.plugins.twin.spacecraft.spacecraft_instrument import InstrumentAdapter
from planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference


def observation_goal(source, *, duration_s, windows, contract, orientation,
                     time_quantum_s=60., optional=False, survey_id=None, sandbox=False):
    """Связать координаты ICRF, прибор, физические параметры и научные компоненты.

Не генерирует траекторию сканирования или источник питания. Их задаёт контракт.
scientific_value, priority, urgency независимы; partial science явно разрешается.
"""
    mode = source["mode"]
    if mode not in {"point", "scan_bkna", "scan_spacecraft", "spectral_survey", "calibration"}:
        raise PlannerError("OBSERVATION_MODE_UNKNOWN", "Неизвестный режим Single Dish", mode=mode)
    if source.get("frame") != "ICRF" or not source.get("enabled", True):
        raise PlannerError("SOURCE_INVALID", "Нужен включённый источник в ICRF")
    ra, dec = source["ra_rad"], source["dec_rad"]
    if not 0 <= ra < 2 * math.pi or not -math.pi / 2 <= dec <= math.pi / 2:
        raise PlannerError("SOURCE_INVALID", "Координаты должны быть в радианах ICRF")
    if (not 0 < time_quantum_s < math.inf or not 0 < duration_s < math.inf
            or not math.isclose(duration_s / time_quantum_s, round(duration_s / time_quantum_s), abs_tol=1e-8, rel_tol=0)
            or not isinstance(windows, (list, tuple)) or (windows and not any(w.end_s - w.start_s >= duration_s for w in windows))):
        raise PlannerError("OBSERVATION_INTERVAL_INVALID", "Длительность должна лежать на сетке и помещаться в окно")
    if type(sandbox) is not bool:
        raise PlannerError('OBSERVATION_CONTRACT_INVALID', 'sandbox должен быть boolean')
    try:
        instrument = deepcopy(contract["instrument"])
        resources = instrument["exclusive_resources"]
        power = instrument["additional_power_w"]
        if (not instrument["name"] or not instrument["provenance"] or not resources
                or not isinstance(resources, list) or any(not isinstance(r, str) or not r for r in resources)
                or not 0 <= power < math.inf or len(resources) != len(set(resources))):
            raise ValueError("instrument")
        quaternion = attitude_for_target(unit_direction(ra, dec), orientation["telescope_axis_body"],
                                         orientation["reference_axis_body"], contract["roll_rad"])
        params = {"instrument": instrument, "additional_power_w": power,
                  "target_quaternion_wxyz": quaternion, "pointing_tolerance_rad": contract["pointing_tolerance_rad"],
                  "soap": {"kind": "stop"}, "produces_observations": mode != "calibration",
                  "requires_pointing": True,
                  "partial_science_allowed": contract["partial_science_allowed"],
                  "low_priority_too": source.get("low_priority_too", False),
                  "scientific_value": source["scientific_value"], "urgency": source["urgency"],
                  "bands": deepcopy(instrument["bands"]), "recording_streams": deepcopy(instrument["recording_streams"])}
        if not isinstance(params["partial_science_allowed"], bool) or not math.isfinite(contract["roll_rad"]):
            raise ValueError("science or roll")
        if any(not 0 <= source[k] < math.inf for k in ("priority", "scientific_value", "urgency")):
            raise ValueError("science values")
        if mode == "scan_bkna":
            params["instrument_contract"] = deepcopy(contract["instrument_contract"])
            scan = params["instrument_contract"]["scan"]
            if scan.get("position_angle_frame", POSITION_ANGLE_FRAME) != POSITION_ANGLE_FRAME:
                raise ValueError("position angle frame")
            scan.update(position_angle_frame=POSITION_ANGLE_FRAME, center_icrf_rad=[ra, dec],
                        field_axis_body=field_axis_body([ra, dec], scan["position_angle_rad"], quaternion))
        elif mode == "scan_spacecraft":
            params.update(soap={"kind": "scan", "velocity_rad_s": deepcopy(contract["velocity_rad_s"])},
                          attitude_trajectory=deepcopy(contract["attitude_trajectory"]),
                          max_angular_rate_rad_s=deepcopy(contract["max_angular_rate_rad_s"]))
        from planner.plugins.scheduler.spacecraft.spacecraft_predicates import predicate_groups
        params['predicates'] = predicate_groups(contract.get('predicates', {}))
        for flag in ('flag_is_slew_needed', 'flag_is_calibration_needed'):
            if flag in contract:
                if type(contract[flag]) is not bool:
                    raise ValueError(flag)
                params[flag] = contract[flag]
        if 'memory' in contract:
            memory = contract['memory']
            if (not isinstance(memory, dict) or set(memory) - {'storage_policy', 'estimated_bytes'}
                    or memory.get('storage_policy') is not None and not isinstance(memory['storage_policy'], str)
                    or memory.get('estimated_bytes') is not None and
                        (type(memory['estimated_bytes']) is not int or memory['estimated_bytes'] < 0)):
                raise ValueError('memory')
            params['memory'] = deepcopy(memory)
        if 'object_history_ref' in contract:
            if contract['object_history_ref'] is not None and not isinstance(contract['object_history_ref'], str):
                raise ValueError('object_history_ref')
            params['object_history_ref'] = contract['object_history_ref']
        if survey_id:
            params["survey_id"] = survey_id
        if params.get("flag_is_calibration_needed"):
            params["calibration_request"] = deepcopy(contract["calibration_request"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PlannerError("OBSERVATION_CONTRACT_INVALID", "Заполните контракт прибора, ориентации и научных требований") from exc
    from planner.plugins.science.spacecraft.spacecraft_catalogue_identity import goal_catalogue_provenance
    goal = ObservationGoal(name=f"observe-{source['source_id']}", target_id=source["source_id"], kind=mode,
                           duration_s=float(duration_s), windows=[w.clone() for w in windows],
                           resources=list(dict.fromkeys(["spacecraft", *resources])), priority=source["priority"],
                           optional=optional, parameters=params, provenance=goal_catalogue_provenance(source))
    pointing_reference(params, duration_s)
    InstrumentAdapter.validate(Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=mode,
                                      start_s=0., duration_s=duration_s, resources=goal.resources, parameters=params))
    return goal
