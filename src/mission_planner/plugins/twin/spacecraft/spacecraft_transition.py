"""L3 spacecraft/svlbi: измеренные сроки SOAP и компактное evidence перехода.

ACTUAL_DURATION сохраняется как сообщённый native срок. При неудаче это может
быть требуемая длительность, а не время успешно исполненного перенаведения.
Ни исходное расписание, ни модель динамики здесь не изменяются.
"""

import json
import math
import re
from pathlib import Path

from mission_planner.domain import Violation
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.time import utc_time
from mission_planner.physics.units import convert_value


def action_duration_feedback(schedule, native):
    """Передать превышенный native срок slew в существующий feedback/repair.

    Другие режимы имеют собственную семантику длительности. Отсутствие отчёта
    не подменяется длительностью из плана; это явно отсутствующее измерение.
    """
    path = native.artifacts.get("action_outcomes")
    if not path:
        return [], {}, []
    try:
        from soap_adapter.output_info import duration_roundoff_s
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document["schema_version"] != "soap-action-outcomes-1.0":
            raise ValueError("Unknown outcome schema")
        epoch = utc_time(schedule.scenario.epoch_utc)
        errors, hints, measurements = [], {}, []
        seen = set()
        for row in document["records"]:
            if row["mode"] != "slew":
                continue
            start = float((utc_time(row["start_time_utc"]) - epoch).to_value("sec"))
            matched = [a for a in schedule.actions if a.parameters.get("soap", {}).get("kind") == "slew"
                       and abs(a.start_s - start) <= 1e-6]
            if len(matched) != 1:
                raise ValueError("Slew outcome must match exactly one action")
            action = matched[0]
            requested, reported = row["duration_s"], row["sd_time_s"]
            if (action.name in seen or type(row["isObserved"]) is not bool
                    or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                           for value in (requested, reported))
                    or abs(requested - action.duration_s) > duration_roundoff_s(row['start_time_utc'], requested)):
                raise ValueError("Inconsistent native action duration")
            seen.add(action.name)
            measurements.append({"action_id": action.name, "goal_id": action.goal_id,
                                 "start_s": action.start_s, "requested_duration_s": requested,
                                 "native_reported_duration_s": reported, "is_observed": row["isObserved"],
                                 "measurement_source": "SOAP.OutputInfo.ACTUAL_DURATION"})
            if reported > action.duration_s + duration_roundoff_s(row['start_time_utc'], reported):
                # Repair резервирует ближайшее целое число базовых квантов.
                quantum = schedule.scenario.time_quantum_s
                hints[action.goal_id] = math.ceil((reported - 1e-8) / quantum) * quantum
                errors.append(Violation(name="native-duration-" + action.name, code="SLEW_DURATION_TOO_SHORT",
                    message="SOAP сообщил срок перенаведения больше выделенного интервала",
                    activity_ids=[action.name], observed=reported, limit=action.duration_s,
                    time_range=[action.start_s, action.get_end_s()]))
        return errors, hints, measurements
    except (OSError, ValueError, KeyError, TypeError, OverflowError, PlannerError) as error:
        return [Violation(name="native-duration-invalid", code="SOAP_DURATION_OUTPUT_INVALID", severity="unknown",
                          message="Нельзя сопоставить native длительности с действиями", observed=str(error))], {}, []


def native_evidence(result):
    """Читать фактический hash binary из паспорта вызова, а не из имени установки."""
    from mission_planner.domain.simulation import SimulatorResultEnvelope, native_result_view, simulator_result
    source = result.provenance.get('soap_result')
    native = native_result_view(source)
    saved = (simulator_result(source) if isinstance(source, SimulatorResultEnvelope) or
             isinstance(source, dict) and source.get('type') == 'SimulatorResultEnvelope' else None)
    evidence = {"status": native.get("status"), "run_id": native.get("run_id"),
                "issues": list(native.get("issues", [])), "artifacts": dict(native.get("artifacts", {})),
                "binary_hash": None, "inputs_unchanged": None,
                "measurement_source": "soap_native" if native else "custom_twin",
                "action_durations": list(result.provenance.get("native_action_durations", []))}
    path = evidence["artifacts"].get("provenance")
    inline = saved.provenance.get('native_receipt') if saved is not None else None
    if path or inline is not None:
        try:
            if inline is not None:
                from mission_planner.storage.local_project_store import digest
                if digest(inline) != saved.provenance.get('native_receipt_hash'):
                    raise ValueError('Native receipt identity changed')
                receipt = inline
            else:
                receipt = json.loads(Path(path).read_text(encoding="utf-8"))
            before, after = receipt["before"], receipt["after"]
            unchanged = receipt["inputs_unchanged"] is True and before == after
            value = before.get("executable_sha256")
            if unchanged and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                evidence["binary_hash"] = value
            evidence["inputs_unchanged"] = unchanged
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            evidence["inputs_unchanged"] = None
    return evidence


def sampled_margins(result, *, start_s=0.):
    """Минимумы явно опубликованных запасов на отсчётах выбранного интервала.

    Не интерполирует отсутствующие строки и не утверждает непрерывную проверку.
    Нулевая величина сохраняется; отсутствующий канал не появляется как ноль.
    """
    fields = {key: unit for key, unit in result.telemetry_units.items()
              if "margin" in key or key in {"memory_free_bytes"}}
    values, samples, units = {}, {}, dict(fields)
    for row in result.telemetry:
        moment = row.get("time_s")
        if type(moment) not in (int, float) or not math.isfinite(moment):
            raise PlannerError("TRANSITION_OUTPUT_INVALID", "Нет конечной временной метки телеметрии")
        if moment < start_s - 1e-6 or moment > result.schedule.scenario.horizon_s + 1e-6:
            continue
        for key, unit in fields.items():
            value = row.get(key)
            components = list(enumerate(value)) if isinstance(value, (list, tuple)) else [(None, value)]
            for index, component in components:
                field = key if index is None else f"{key}[{index}]"
                if type(component) not in (int, float):
                    continue
                try:
                    number = convert_value(component, unit, unit, field=field)
                except (PlannerError, OverflowError) as error:
                    raise PlannerError("TRANSITION_OUTPUT_INVALID", "Неверная числовая телеметрия", field=field) from error
                units[field] = unit
                values[field] = min(values.get(field, number), number)
                samples[field] = samples.get(field, 0) + 1
    return {key: {"value": values.get(key), "unit": unit, "scope": "sampled",
                  "samples": samples.get(key, 0), "start_s": start_s, "end_s": result.schedule.scenario.horizon_s}
            for key, unit in units.items()}
