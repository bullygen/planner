"""Независимый допуск learned L1/L2; общий для всех научных сценариев.

Benchmark L2 не даёт разрешение L1, и наоборот. Сохранённые content-addressed
evidence, веса, dataset, версии и параметры поиска проверяются до применения.
"""

from planner.runtime.provenance import software_manifest
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
    read_approval_summary,
    read_summary,
)


def benchmark_role(configuration):
    role = configuration.get("role", "l2")
    if role not in ("l1", "l2"):
        raise PlannerError("BENCHMARK_ROLE_INVALID", "Роль benchmark: l1 или l2")
    return role


def objective_definitions(scenario):
    """Имя head не разрешает молча менять единицы или смысл научной метрики."""
    return {item["name"]: {key: item.get(key) for key in ("source", "metric", "direction", "unit", "reduction", "bound")}
            for item in scenario.config.get("objectives", [])}


def checked_evidence(planner, entry, benchmark):
    """Проверить подтверждение перед явным VALIDATED/PRODUCTION переходом."""
    if benchmark.model_hash != entry.contract["weights_sha256"] or benchmark.dataset_hash != entry.contract["training_dataset_id"]:
        raise PlannerError("BENCHMARK_MODEL_MISMATCH", "Benchmark относится к другим весам или dataset")
    evidence = read_summary(planner, benchmark, entry.contract)
    if evidence is None:
        raise PlannerError('BENCHMARK_EVIDENCE_REQUIRED', 'Нужен полный benchmark с сохранённым compact evidence')
    current = software_manifest(planner=planner)
    if evidence["versions"] != current:
        raise PlannerError("BENCHMARK_VERSION_MISMATCH", "Код/внешние зависимости изменились; повторите benchmark")
    if not benchmark.metrics.get("passed") or not benchmark.metrics.get("gates") or not all(benchmark.metrics["gates"].values()):
        raise PlannerError("MODEL_BENCHMARK_FAILED", "Не выполнены критерии допуска", gates=benchmark.metrics.get("gates"))
    return {"name": benchmark.name, "results_ref": benchmark.provenance["results_ref"], 'summary_ref': evidence['summary_ref'],
            **{key: evidence[key] for key in ("configuration", "metrics", "versions", "model_hash", "dataset_hash")}}


def checked_benchmarks(planner, entry, attributes):
    """Одинаковый gate регистрации и promotion, включая ссылки @benchmark в DAG."""
    from planner.domain import BenchmarkRun
    if "benchmarks" in attributes and "benchmark" in attributes:
        raise PlannerError("BENCHMARK_REQUIRED", "Используйте одно из полей benchmark/benchmarks")
    values = attributes.get("benchmarks", [attributes.get("benchmark")])
    if not isinstance(values, list) or not values:
        raise PlannerError("BENCHMARK_REQUIRED", "Укажите benchmark либо benchmarks")
    record = {"schema": "model-approvals-1.0", "roles": {}}
    for value in values:
        if isinstance(value, str):
            value = planner.project.get_item(value)
        if not isinstance(value, BenchmarkRun):
            raise PlannerError("BENCHMARK_REQUIRED", "Нужен завершённый BenchmarkRun: имя или объект")
        role = benchmark_role(value.configuration)
        if role in record["roles"]:
            raise PlannerError("BENCHMARK_ROLE_DUPLICATE", "Для каждой роли нужен один benchmark")
        record["roles"][role] = checked_evidence(planner, entry, value)
    return record


def production_approval(planner, entry, role, configuration, *, definitions=None):
    """Вернуть причину fallback; отсутствие/подмена evidence не включает модель."""
    if entry.state != "PRODUCTION":
        return "0711_MODEL_NOT_PRODUCTION"
    approval = entry.benchmark.get("roles", {}).get(role)
    if not approval:
        return "1064_ROLE_BENCHMARK_REQUIRED"
    try:
        evidence = read_approval_summary(planner, approval)
        if benchmark_role(evidence["configuration"]) != role:
            return "0132_BENCHMARK_ROLE_MISMATCH"
        if definitions is not None and evidence.get("objective_definitions") != definitions:
            return "0937_PRODUCTION_OBJECTIVES_NOT_BENCHMARKED"
        if evidence["model_hash"] != entry.contract["weights_sha256"] or evidence["dataset_hash"] != entry.contract["training_dataset_id"]:
            return "0125_BENCHMARK_MODEL_MISMATCH"
        if not evidence["metrics"].get("passed") or not evidence["metrics"].get("gates") or not all(evidence["metrics"]["gates"].values()):
            return "0695_MODEL_BENCHMARK_FAILED"
        if evidence["versions"] != software_manifest(planner=planner):
            return "0936_PRODUCTION_BENCHMARK_STALE"
        expected = evidence["configuration"]["inference" if role == "l2" else "search_contract"]
        actual = configuration
        if role == "l1":
            if not set(actual["decision_kinds"]) <= set(expected["decision_kinds"]):
                return "0938_PRODUCTION_SEARCH_NOT_BENCHMARKED"
            actual = dict(actual, decision_kinds=expected["decision_kinds"])
        if expected != actual:
            return "0938_PRODUCTION_SEARCH_NOT_BENCHMARKED"
    except PlannerError as error:
        return error.code
    except (KeyError, TypeError, ValueError, OSError):
        return "0124_BENCHMARK_EVIDENCE_UNAVAILABLE"
    return None
