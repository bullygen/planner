"""Потоковый resource ledger spacecraft/svlbi на существующем балансе L3.

Строки не накапливаются в RAM. Состояние FIFO хранит интервалы действий,
а размер списка сохраняемых нарушений ограничен независимо от горизонта.
"""

import math
from copy import deepcopy

from mission_planner.domain import Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.resource_ledger import ResourceLedgerReport
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace


class SpacecraftResourceLedger:
    """Энергия/тепло/SSD/связь на общей сетке; динамика SOAP оценивается отдельно."""

    def __init__(self, *, max_violation_records=128, required_coverage=("energy", "thermal", "storage", "downlink", "propellant")):
        if type(max_violation_records) is not int or max_violation_records < 1:
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Нужен положительный предел страницы нарушений")
        supported = {"energy", "thermal", "storage", "downlink", "data_lineage", "propellant"}
        if (not isinstance(required_coverage, (list, tuple)) or any(not isinstance(key, str) or key not in supported for key in required_coverage)
                or len(set(required_coverage)) != len(required_coverage)):
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Неизвестные или повторные подсистемы")
        self.max_violation_records = max_violation_records
        self.required_coverage = tuple(required_coverage)

    def evaluate(self, schedule, *, sample_sink=None, violation_sink=None, control_check=None,
                 native_telemetry=None, failed_downlinks=(), receiver_admissions=None):
        """Проверить весь горизонт, передать каждый отсчёт sink и вернуть O(1) агрегаты.

        Память FIFO зависит от числа действий/событий, а не числа регулярных
        отсчётов. Переданный вызывающим sink сам отвечает за своё хранение.
        """
        if schedule.scenario.scenario not in {"spacecraft", "svlbi"}:
            raise PlannerError("RESOURCE_LEDGER_UNSUPPORTED", "Этот ledger относится к КА/КРСДБ")
        if any(sink is not None and not callable(sink) for sink in (sample_sink, violation_sink, control_check)):
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Sink/check должны быть вызываемыми")
        from mission_planner.plugins.twin.spacecraft.spacecraft_battery import validate_battery
        from mission_planner.plugins.twin.spacecraft.spacecraft_passport import validate_attached_passport
        from mission_planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
        validate_attached_passport(schedule.scenario)
        validate_battery(schedule.scenario)
        validate_thermal(schedule.scenario)
        missing = [action.name for action in schedule.actions if action.parameters.get("additional_power_w") is None]
        if missing:
            # Legacy API сохраняет прежний default; новый ledger не превращает
            # отсутствующую энергетическую цену в физический нуль.
            return ResourceLedgerReport("UNKNOWN", {}, {"samples": 0, "retained_samples": 0,
                "violation_records": 0, "missing_action_power": missing, "required_coverage": list(self.required_coverage)},
                {name: "not_evaluated" for name in ("energy", "thermal", "storage", "downlink", "data_lineage", "propellant")},
                {"samples": "1", "retained_samples": "1", "violation_records": "1"}, ())
        config = schedule.scenario.config["resources"]
        battery = config["battery"]
        totals = {key: 0. for key in ("solar_energy_j", "load_energy_j", "curtailed_energy_j",
                                      "conversion_loss_j", "generated_bytes", "recorded_bytes", "unique_delivered_bytes")}

        def emit(row):
            duration = row["time_s"] - row["start_s"]
            generated = row["solar_w"] * duration
            consumed = row["load_w"] * duration
            curtailed = row["curtailed_energy_j"]
            net = generated - consumed
            losses = ((net - curtailed) * (1. - battery["charge_efficiency"]) if net >= 0
                      else -net * (1. / battery["discharge_efficiency"] - 1.))
            for key, value in (("solar_energy_j", generated), ("load_energy_j", consumed),
                               ("curtailed_energy_j", curtailed), ("conversion_loss_j", losses),
                               ("generated_bytes", row["generated_bytes"]), ("recorded_bytes", row["recorded_bytes"]),
                               ("unique_delivered_bytes", math.fsum(row["sent_bytes"]))):
                totals[key] += value
            if sample_sink is not None:
                sample_sink(row)

        def emit_violation(violation):
            if violation_sink is not None:
                violation_sink(violation.to_dict())

        violations, trace, final = spacecraft_resource_trace(schedule, failed_downlinks=failed_downlinks,
            native_telemetry=native_telemetry, receiver_admissions=receiver_admissions, retain_trace=False, sample_sink=emit,
            violation_sink=emit_violation, max_violation_records=self.max_violation_records,
            control_check=control_check)
        if trace:
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Потоковый режим не должен сохранять trace")
        coverage = {"energy": "modeled", "storage": "modeled", "downlink": "modeled",
                    "thermal": "modeled" if final.get("temperature_k") is not None else "not_modeled",
                    "propellant": "modeled" if final.get("propellant_kg") is not None else "not_modeled",
                    "data_lineage": "modeled" if final.get("storage_order") == "fifo" else "not_modeled"}
        lost = math.fsum(final.get("storage_lost_buffered_bytes", []))
        initial_used = math.fsum(config["storage"]["initial_used_bytes"])
        final_used = math.fsum(final["storage_used_bytes"])
        energy_change = (final["battery_charge_ah"] - battery["initial_charge_ah"]) * battery["bus_voltage_v"] * 3600.
        totals.update(stored_energy_change_j=energy_change, lost_buffered_bytes=lost,
            storage_balance_residual_bytes=initial_used + totals["recorded_bytes"] - totals["unique_delivered_bytes"] - lost - final_used,
            energy_balance_residual_j=totals["solar_energy_j"] - totals["load_energy_j"] - totals["curtailed_energy_j"]
                                      - totals["conversion_loss_j"] - energy_change)
        summary = {**deepcopy(final["resource_trace_summary"]), **totals,
                   "required_coverage": list(self.required_coverage),
                   "source_kind": "synthetic" if schedule.scenario.sandbox else "unknown",
                   "measurement_source": "scheduled_actions_and_resource_model",
                   "native_telemetry_supplied": native_telemetry is not None}
        if any(not math.isfinite(value) for value in totals.values()):
            raise PlannerError("RESOURCE_NUMERIC_INVALID", "Сводка балансов вышла за числовую область")
        # Независимые агрегатные тождества используют потоки, потери и изменение
        # состояния. Допуск численного сравнения сохраняется явно, не является
        # аппаратным допуском или дополнительной физической моделью.
        energy_scale = max(1., battery["initial_charge_ah"] * battery["bus_voltage_v"] * 3600.,
                           abs(final["battery_charge_ah"] * battery["bus_voltage_v"] * 3600.),
                           totals["solar_energy_j"], totals["load_energy_j"])
        storage_scale = max(1., initial_used, final_used, totals["recorded_bytes"], totals["unique_delivered_bytes"])
        checks = {}
        for name, residual, scale, unit in (("energy", totals["energy_balance_residual_j"], energy_scale, "J"),
                                             ("storage", totals["storage_balance_residual_bytes"], storage_scale, "byte")):
            tolerance = max(1e-6, 1e-10 * scale)
            checks[name] = {"residual": residual, "tolerance": tolerance, "unit": unit, "passed": abs(residual) <= tolerance}
            if abs(residual) > tolerance:
                violation = Violation(name=f"{name}-conservation", code=f"{name.upper()}_CONSERVATION",
                    message="Не выполнено агрегатное тождество сохранения", observed=residual, limit=tolerance,
                    time_range=[0., schedule.scenario.horizon_s])
                summary["violation_records"] += 1
                summary["violation_severity_counts"]["hard"] += 1
                counts = summary["violation_counts"]
                counts[violation.code] = counts.get(violation.code, 0) + 1
                if len(violations) < self.max_violation_records:
                    violations.append(violation)
                emit_violation(violation)
        summary["retained_violation_records"] = len(violations)
        summary["violations_truncated"] = summary["violation_records"] > len(violations)
        summary["conservation_checks"] = checks
        final["resource_trace_summary"] = {key: deepcopy(summary[key]) for key in final["resource_trace_summary"]}
        status = ("INVALID" if summary["violation_severity_counts"]["hard"] else "UNKNOWN" if (
            summary["violation_severity_counts"]["unknown"] or any(coverage[key] != "modeled" for key in self.required_coverage)) else "VALID")
        units = {key: "J" if key.endswith("_j") else "byte" for key in totals}
        units.update(samples="1", retained_samples="1", violation_records="1", retained_violation_records="1")
        units.update({"summary." + key: unit for key, unit in list(units.items())})
        from mission_planner.plugins.twin.spacecraft.spacecraft_units import telemetry_units
        units.update({"final_state." + key: unit for key, unit in telemetry_units(0, {}).items() if key in final})
        return ResourceLedgerReport(status, final, summary, coverage, units,
                                    tuple(violation.to_dict() for violation in violations))
