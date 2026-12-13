"""Нормализация результатов и парное сравнение по единицам эксперимента.

Отсутствующие/недопустимые результаты сохраняются, но не становятся нулями.
CI строится по средним независимых семейств, не по слотам одной миссии.
"""

import math
from collections import Counter, defaultdict
from copy import deepcopy

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.physics.units import convert_value, physical_unit
from planner.plugins.experiment.experiments import RUN_FORMAT
from planner.plugins.experiment.experiments import SCOPES
from planner.plugins.experiment.experiments import ExperimentProtocol
from planner.ports.schema import finite_number
from planner.storage.local_project_store import digest


def run_key(protocol_hash, case_id, method_id, seed):
    return digest({"protocol_hash": protocol_hash, "case_id": case_id, "method_id": method_id, "seed": seed})


def run_record(protocol, *, case_id, method_id, seed, observed_input_hash, status,
               metrics, verified_scopes, checks, resource_usage, provenance):
    """Проверить сопоставимость предоставленного исхода; это не запуск модели."""
    if type(protocol) is not ExperimentProtocol:
        protocol = ExperimentProtocol.from_dict(protocol.to_dict())
    definition = protocol.to_dict()
    case = next((case for case in definition["inputs"]["cases"] if case["case_id"] == case_id), None)
    methods = {method["method_id"] for method in definition["methods"]}
    if case is None or not isinstance(method_id, str) or method_id not in methods or type(seed) is not int or seed not in definition["uncertainty"]["seeds"]:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Запуск отсутствует в зафиксированной матрице")
    if observed_input_hash != case["input_hash"]:
        raise PlannerError("EXPERIMENT_INPUT_CHANGED", "Метод получил другой вход")
    if not isinstance(status, str) or status not in {"VALID", "INVALID", "UNKNOWN", "NOT_AVAILABLE"}:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Неизвестный статус запуска")
    if (not isinstance(verified_scopes, (list, tuple)) or any(scope not in SCOPES for scope in verified_scopes)
            or len(set(verified_scopes)) != len(verified_scopes)):
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужны явные виды проведённых проверок")
    metric_specs = protocol.metrics
    if not isinstance(metrics, dict) or not set(metrics) <= {metric.metric_id for metric in metric_specs}:
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "Результат содержит незаявленные метрики")
    normalized = {}
    for metric in metric_specs:
        raw = metrics.get(metric.metric_id)
        entry = {"value": None, "unit": metric.unit, "status": "UNKNOWN", "scope": metric.scope,
                 "source_value": None, "source_unit": None, "source_ref": None, "reason": "not_reported",
                 "identifiable": None, "predicted": False}
        if raw is not None:
            if not isinstance(raw, dict) or set(raw) - {"value", "unit", "source_ref", "reason", "identifiable", "predicted"}:
                raise PlannerError("EXPERIMENT_METRIC_INVALID", "Неверная запись метрики", metric=metric.metric_id)
            if ("predicted" in raw and type(raw["predicted"]) is not bool
                    or raw.get("identifiable") is not None and type(raw["identifiable"]) is not bool):
                raise PlannerError("EXPERIMENT_METRIC_INVALID", "predicted/identifiable требуют boolean", metric=metric.metric_id)
            if any(raw.get(key) is not None and not isinstance(raw[key], str) for key in ("source_ref", "reason")):
                raise PlannerError("EXPERIMENT_METRIC_INVALID", "Источник и причина должны быть строками", metric=metric.metric_id)
            source_unit = raw.get("unit")
            if source_unit is not None:
                physical_unit(source_unit)
                convert_value(1., source_unit, metric.unit, field=metric.metric_id)
            entry.update(source_unit=source_unit, source_ref=raw.get("source_ref"), reason=raw.get("reason"),
                         source_value=deepcopy(raw.get("value")), identifiable=raw.get("identifiable"),
                         predicted=raw.get("predicted", False))
            if raw.get("value") is not None:
                # Проверить значение/единицу и при неподтверждённом scope, чтобы
                # неправильная размерность не маскировалась неизвестностью.
                try:
                    value = convert_value(raw["value"], source_unit, metric.unit, field=metric.metric_id)
                except OverflowError as error:
                    raise PlannerError("EXPERIMENT_METRIC_INVALID", "Значение слишком велико", metric=metric.metric_id) from error
                if raw.get("predicted", False) is not False:
                    entry["reason"] = "prediction_is_not_confirmed_measurement"
                elif metric.scope not in verified_scopes:
                    entry["reason"] = "required_scope_not_verified"
                elif metric.requires_identifiable and raw.get("identifiable") is not True:
                    entry["reason"] = "unidentifiable_or_rank_not_checked"
                elif not isinstance(raw.get("source_ref"), str) or not raw["source_ref"].strip():
                    entry["reason"] = "measurement_source_missing"
                else:
                    entry.update(value=value, status="VALID", reason=None)
            else:
                entry["reason"] = entry["reason"] or "measurement_unavailable"
        normalized[metric.metric_id] = entry
        if metric.required and entry["status"] != "VALID" and status == "VALID":
            status = "UNKNOWN"
    if not isinstance(checks, dict):
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужны результаты проверок")
    for name, check in checks.items():
        if (not isinstance(name, str) or not isinstance(check, dict) or not isinstance(check.get("status"), str)
                or check["status"] not in {"VALID", "INVALID", "UNKNOWN", "NOT_AVAILABLE"}):
            raise PlannerError("EXPERIMENT_RUN_INVALID", "Неверный статус проверки", check=name)
        if check["status"] == "VALID" and (not isinstance(check.get("source_ref"), str) or not check["source_ref"].strip()):
            raise PlannerError("EXPERIMENT_RUN_INVALID", "Проверка VALID требует источник evidence", check=name)
    usage_fields = {"wall_time_s", "cpu_time_s", "peak_rss_bytes", "peak_gpu_vram_bytes", "simulator_calls", "disk_bytes"}
    if not isinstance(resource_usage, dict) or set(resource_usage) != usage_fields:
        raise PlannerError("EXPERIMENT_USAGE_INVALID", "Измеренные ресурсы задаются явно, неизвестные — null")
    for key, value in resource_usage.items():
        if value is None:
            continue
        if not finite_number(value) or value < 0:
            raise PlannerError("EXPERIMENT_USAGE_INVALID", "Неверное измерение ресурса", field=key)
        if key not in ("wall_time_s", "cpu_time_s") and type(value) is not int:
            raise PlannerError("EXPERIMENT_USAGE_INVALID", "Байты и вызовы задаются целыми числами", field=key)
    limits = {"wall_time_s": "wall_time_s", "cpu_time_s": "cpu_time_s", "peak_rss_bytes": "rss_bytes",
              "peak_gpu_vram_bytes": "gpu_vram_bytes", "simulator_calls": "simulator_calls", "disk_bytes": "disk_bytes"}
    exceeded = [key for key, target in limits.items() if resource_usage[key] is not None
                and resource_usage[key] > definition["compute_budget"][target]]
    usage_complete = all(value is not None for value in resource_usage.values())
    checks = deepcopy(checks)
    checks["compute_budget"] = {"status": "INVALID" if exceeded else "VALID" if usage_complete else "UNKNOWN",
                               "source_ref": "resource_usage:" + digest(resource_usage), "exceeded": exceeded}
    if exceeded:
        status = "INVALID"
    elif not usage_complete and status == "VALID":
        status = "UNKNOWN"
    required_checks = definition["fidelity_policy"]["required_checks"]
    if any(checks.get(name, {}).get("status") == "INVALID" for name in required_checks):
        status = "INVALID"
    elif status == "VALID" and any(checks.get(name, {}).get("status") != "VALID" for name in required_checks):
        status = "UNKNOWN"
    if not isinstance(provenance, dict):
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужен паспорт фактического исполнения")
    for key in ("model_identity", "hardware_identity"):
        if key in provenance and (not isinstance(provenance[key], str) or not provenance[key].strip()):
            raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужен непустой идентификатор", field=key)
    data = {"schema_version": RUN_FORMAT, "protocol_hash": definition["protocol_hash"],
            "case_id": case_id, "method_id": method_id, "seed": seed, "family_id": case["family_id"], "split": case["split"],
            "input_hash": observed_input_hash, "status": status, "metrics": normalized,
            "verified_scopes": list(verified_scopes), "checks": checks,
            "resource_usage": deepcopy(resource_usage), "provenance": deepcopy(provenance)}
    data["run_key"] = run_key(definition["protocol_hash"], case_id, method_id, seed)
    try:
        data["record_hash"] = digest(data)
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Результат должен быть конечными JSON данными") from error
    return data


def validate_run(protocol, record):
    """Проверить hash и смысл сохранённых полей, включая повторную нормализацию."""
    fields = {"schema_version", "protocol_hash", "case_id", "method_id", "seed", "family_id", "split", "input_hash",
              "status", "metrics", "verified_scopes", "checks", "resource_usage", "provenance", "run_key", "record_hash"}
    if not isinstance(record, dict) or set(record) != fields or record.get("schema_version") != RUN_FORMAT:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужен объект результата")
    metric_fields = {"value", "unit", "status", "scope", "source_value", "source_unit", "source_ref", "reason",
                     "identifiable", "predicted"}
    if not isinstance(record["metrics"], dict) or any(not isinstance(row, dict) or set(row) != metric_fields
                                                      for row in record["metrics"].values()):
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "Повреждён формат сохранённой метрики")
    if set(record["metrics"]) != {metric.metric_id for metric in protocol.metrics}:
        raise PlannerError("EXPERIMENT_METRIC_INVALID", "Сохранённый результат должен явно содержать все метрики")
    value = deepcopy(record)
    try:
        identity = digest({k: v for k, v in value.items() if k != "record_hash"})
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Повреждён JSON результата") from error
    if value["record_hash"] != identity or value.get("protocol_hash") != protocol.content_hash:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Результат изменён или относится к другому протоколу")
    raw = {key: {"value": row["source_value"], "unit": row["source_unit"], "source_ref": row["source_ref"],
                 "reason": row["reason"], "identifiable": row["identifiable"], "predicted": row["predicted"]}
           for key, row in value["metrics"].items()}
    rebuilt = run_record(protocol, case_id=value["case_id"], method_id=value["method_id"], seed=value["seed"],
        observed_input_hash=value["input_hash"], status=value["status"], metrics=raw,
        verified_scopes=value["verified_scopes"], checks=value["checks"], resource_usage=value["resource_usage"],
        provenance=value["provenance"])
    for key in ("run_key", "family_id", "split", "status"):
        if value[key] != rebuilt[key]:
            raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Внутренние связи результата не совпадают", field=key)
    for key, row in value["metrics"].items():
        if any(row[field] != rebuilt["metrics"][key][field] for field in ("status", "value", "unit", "scope")):
            raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Подменена доступность метрики", metric=key)
    return value


def run_product(protocol, record, *, name="experiment-run"):
    value = validate_run(protocol, record)
    return DataProduct(name=name, format_id=RUN_FORMAT, data=value,
        data_schema={"type": "object", "required": ["record_hash", "protocol_hash", "run_key", "metrics", "status"]},
        provenance={"record_hash": value["record_hash"], "protocol_hash": protocol.content_hash})


def read_run(protocol, product):
    if not isinstance(product, DataProduct) or product.format_id != RUN_FORMAT:
        raise PlannerError("EXPERIMENT_RUN_INVALID", "Нужен результат экспериментального запуска")
    value = validate_run(protocol, product.data)
    if product.provenance.get("record_hash") != value["record_hash"]:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Паспорт результата изменён")
    return value


def compare_runs(protocol, records):
    """Парные оценки, раздельные splits, явная условность при неполных исходах."""
    return _compare_validated(protocol, (validate_run(protocol, record) for record in records))


def _compare_validated(protocol, records):
    from planner.physics.statistics.statistics import family_interval
    definition = protocol.to_dict()
    runs = {}
    for value in records:
        if value["run_key"] in runs:
            raise PlannerError("EXPERIMENT_DUPLICATE_RUN", "Нельзя выбирать лучший из повторов той же ячейки матрицы")
        runs[value["run_key"]] = value
    metric_specs = protocol.metrics
    comparisons = []
    splits = sorted({case["split"] for case in definition["inputs"]["cases"]})
    for split in splits:
        cases = [case for case in definition["inputs"]["cases"] if case["split"] == split]
        for pair in definition["aggregation"]["baseline_pairings"]:
            for metric in metric_specs:
                grouped, rejected, paired = defaultdict(list), Counter(), []
                expected = len(cases) * len(definition["uncertainty"]["seeds"])
                for case in cases:
                    for seed in definition["uncertainty"]["seeds"]:
                        baseline = runs.get(run_key(definition["protocol_hash"], case["case_id"], pair["baseline"], seed))
                        candidate = runs.get(run_key(definition["protocol_hash"], case["case_id"], pair["candidate"], seed))
                        if baseline is None or candidate is None:
                            rejected["missing_run"] += 1
                            continue
                        if baseline["status"] != "VALID" or candidate["status"] != "VALID":
                            rejected["run_not_valid"] += 1
                            continue
                        model = baseline["provenance"].get("model_identity")
                        if not model or model != candidate["provenance"].get("model_identity"):
                            rejected["model_not_comparable"] += 1
                            continue
                        if metric.kind == "compute":
                            hardware = baseline["provenance"].get("hardware_identity")
                            if not hardware or hardware != candidate["provenance"].get("hardware_identity"):
                                rejected["hardware_not_comparable"] += 1
                                continue
                        left, right = baseline["metrics"][metric.metric_id], candidate["metrics"][metric.metric_id]
                        if left["status"] != "VALID" or right["status"] != "VALID":
                            rejected["metric_unavailable"] += 1
                            continue
                        delta = right["value"] - left["value"]
                        if not math.isfinite(delta):
                            rejected["numeric_range_exceeded"] += 1
                            continue
                        improvement = -delta if metric.direction == "min" else delta
                        grouped[case["family_id"]].append(improvement)
                        paired.append({"case_id": case["case_id"], "seed": seed, "family_id": case["family_id"],
                                       "baseline": left["value"], "candidate": right["value"], "delta": delta,
                                       "improvement": improvement})
                means = [math.fsum(value / len(values) for value in values) for _, values in sorted(grouped.items())]
                statistic = family_interval(means, definition["aggregation"]["confidence"])
                comparisons.append({**pair, "metric_id": metric.metric_id, "unit": metric.unit, "split": split,
                    "direction": metric.direction, "expected_pairs": expected, "complete_pairs": len(paired),
                    "excluded": dict(rejected), "conditional_on_joint_validity": len(paired) != expected,
                    "improvement": statistic, "pairs": paired,
                    "noise_pairing": definition["uncertainty"]["pairing"]})
    expected_runs = len(definition["methods"]) * len(definition["inputs"]["cases"]) * len(definition["uncertainty"]["seeds"])
    return {"schema_version": "experiment-analysis-1.0", "protocol_hash": definition["protocol_hash"],
            "record_hashes": [value["record_hash"] for value in runs.values()],
            "expected_runs": expected_runs, "recorded_runs": len(runs),
            "matrix_complete": len(runs) == expected_runs,
            "run_status_counts": dict(Counter(value["status"] for value in runs.values())),
            "comparisons": comparisons, "independent_unit": "family",
            "independence_assumption": definition["uncertainty"]["independence_assumption"],
            "research_conclusion_supported": False, "manuscript_ready": False, "hardware_certified": False,
            "acceptance_note": "Численная сводка сама по себе не доказывает научную гипотезу или независимость families"}


def analysis_product(report, *, protocol_name, run_sources):
    """Freeze the selected records and the already computed statistical report."""
    value = deepcopy(report)
    value.update(protocol_name=protocol_name, run_sources=deepcopy(run_sources))
    value["analysis_hash"] = digest(value)
    return DataProduct(name="experiment-analysis", format_id="experiment-analysis-1.0", data=value,
        data_schema={"type": "object", "required": ["analysis_hash", "protocol_hash", "record_hashes", "comparisons"]},
        provenance={"analysis_hash": value["analysis_hash"], "protocol_hash": value["protocol_hash"]})


def read_analysis(product):
    """Read frozen statistics; opening an analysis never reruns compare_runs or models."""
    if not isinstance(product, DataProduct) or product.format_id != "experiment-analysis-1.0" or not isinstance(product.data, dict):
        raise PlannerError("EXPERIMENT_ANALYSIS_INVALID", "Нужен сохранённый анализ")
    value = deepcopy(product.data)
    expected = value.pop("analysis_hash", None)
    try:
        matches = (expected == digest(value) and expected == product.provenance.get("analysis_hash")
                   and value["protocol_hash"] == product.provenance.get("protocol_hash")
                   and value["schema_version"] == "experiment-analysis-1.0"
                   and value["record_hashes"] == [row["record_hash"] for row in value["run_sources"]]
                   and len(value["record_hashes"]) == value["recorded_runs"])
    except (TypeError, ValueError, KeyError) as error:
        raise PlannerError("EXPERIMENT_ANALYSIS_INVALID", "Повреждён сохранённый анализ") from error
    if not matches:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Сохранённый анализ изменён")
    return {**value, "analysis_hash": expected}
