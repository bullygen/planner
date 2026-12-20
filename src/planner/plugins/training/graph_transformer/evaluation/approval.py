"""Независимый допуск learned L1/L2; общий для всех научных вариантов.

Benchmark L2 не даёт разрешение L1, и наоборот. Сохранённые content-addressed
evidence, веса, dataset, версии и параметры поиска проверяются до применения.
"""

from planner.runtime.provenance import software_manifest
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import read_summary


def benchmark_role(configuration):
    role = configuration.get("role", "l2")
    if role not in ("l1", "l2"):
        raise PlannerError("BENCHMARK_ROLE_INVALID", "Роль benchmark: l1 или l2")
    return role


def objective_definitions(snapshot):
    """Имя head не разрешает молча менять единицы или смысл научной метрики."""
    return {item["name"]: {key: item.get(key) for key in ("source", "metric", "direction", "unit", "reduction", "bound")}
            for item in snapshot.config.get("objectives", [])}


def benchmark_summaries(planner, contract, benchmarks):
    """Единая проверка контрольных прогонов для отчёта, регистрации и допуска."""
    from planner.domain import BenchmarkRun

    results = {}
    current = None
    for item in benchmarks:
        benchmark = planner.project.get_item(item) if isinstance(item, str) else item
        if not isinstance(benchmark, BenchmarkRun):
            raise PlannerError('BENCHMARK_REQUIRED', 'Выберите сохранённый BenchmarkRun')
        role = benchmark_role(benchmark.configuration)
        if role in results:
            raise PlannerError('BENCHMARK_ROLE_DUPLICATE', 'Для каждой роли нужен один benchmark')
        if benchmark.model_hash != contract['weights_sha256'] or benchmark.dataset_hash != contract['training_dataset_id']:
            raise PlannerError('BENCHMARK_MODEL_MISMATCH', 'Benchmark относится к другой модели или датасету')
        summary = read_summary(planner, benchmark)
        if current is None:
            current = software_manifest(planner=planner)
        results[role] = {**summary, 'name': benchmark.name, 'status': 'recorded',
                         'versions_current': summary['versions'] == current}
    return results


def checked_benchmarks(planner, entry, attributes):
    """Перед допуском требуются актуальные версии и все критерии выбранной роли."""
    if 'benchmarks' in attributes and 'benchmark' in attributes:
        raise PlannerError('BENCHMARK_REQUIRED', 'Используйте одно из полей benchmark/benchmarks')
    values = attributes.get('benchmarks', [attributes.get('benchmark')])
    if not isinstance(values, list) or not values:
        raise PlannerError('BENCHMARK_REQUIRED', 'Укажите benchmark либо benchmarks')
    roles = {}
    for role, result in benchmark_summaries(planner, entry.contract, values).items():
        if not result['versions_current']:
            raise PlannerError('BENCHMARK_VERSION_MISMATCH', 'Код или зависимости изменились, повторите сравнение')
        if not result['metrics']['passed']:
            raise PlannerError('MODEL_BENCHMARK_FAILED', 'Не выполнены критерии допуска', gates=result['metrics']['gates'])
        roles[role] = {key: result[key] for key in ('name', 'results_ref', 'summary_ref', 'configuration',
                                                    'metrics', 'versions', 'model_hash', 'dataset_hash')}
    return {'schema': 'model-approvals-1.0', 'roles': roles}


def production_approval(planner, entry, role, configuration, *, definitions=None):
    """Вернуть причину fallback; отсутствие/подмена evidence не включает модель."""
    if entry.state != "PRODUCTION":
        return "0711_MODEL_NOT_PRODUCTION"
    approval = entry.benchmark.get("roles", {}).get(role)
    if not approval:
        return "1064_ROLE_BENCHMARK_REQUIRED"
    try:
        evidence = read_summary(planner, approval)
        if benchmark_role(evidence["configuration"]) != role:
            return "0132_BENCHMARK_ROLE_MISMATCH"
        if definitions is not None and evidence.get("objective_definitions") != definitions:
            return "0937_PRODUCTION_OBJECTIVES_NOT_BENCHMARKED"
        if evidence["model_hash"] != entry.contract["weights_sha256"] or evidence["dataset_hash"] != entry.contract["training_dataset_id"]:
            return "0125_BENCHMARK_MODEL_MISMATCH"
        if not evidence["metrics"]["passed"]:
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
