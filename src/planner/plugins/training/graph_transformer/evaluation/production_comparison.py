"""§38: регрессия относительно прежних PRODUCTION весов той же роли L1/L2.

Использует те же immutable holdouts и измеренные L3/L4 исходы. Предыдущая
модель загружается после освобождения кандидата; одновременно два encoder
не нужны. Отсутствие предыдущей модели явно записывается в evidence.
"""

import json
import time
from collections import defaultdict
from copy import deepcopy

from planner.domain import BenchmarkRun, DatasetManifest, ModelRegistryEntry
from planner.errors import PlannerError
from planner.runtime.provenance import software_manifest
from planner.plugins.training.core.storage import by_role, iter_records, publish_json, read_json, require_storage
from planner.storage.local_project_store import atomic_json, digest, safe_path


def prepare_previous(planner, entry, dataset, configuration):
    """Закрепить одну запись и approved settings до формирования benchmark identity."""
    role = configuration.get("role", "l2")
    items = planner.project.get_all().values()
    retired = {item.provenance.get("parent_entry") for item in items
               if isinstance(item, ModelRegistryEntry) and item.state == "RETIRED"}
    choices = [item for item in items if isinstance(item, ModelRegistryEntry)
               and item.state == "PRODUCTION" and item.name != entry.name and item.name not in retired
               and role in item.benchmark.get("roles", {})
               and (not dataset.manifest.get("supported_scenarios") or
                    set(dataset.manifest["supported_scenarios"]) & set(item.contract.get("supported_scenarios", [])))]
    requested = configuration.get("previous_model_entry")
    if requested:
        choices = [item for item in choices if item.name == requested]
        if not choices:
            raise PlannerError("PREVIOUS_MODEL_REQUIRED", "Выберите действующую PRODUCTION модель той же роли и сценария")
    if len(choices) > 1:
        raise PlannerError("PREVIOUS_MODEL_AMBIGUOUS", "Укажите previous_model_entry для сравнения", entries=[item.name for item in choices])
    if not choices:
        configuration["previous_production"] = {"status": "not_available", "role": role}
        return None
    previous = choices[0]
    approval = previous.benchmark["roles"][role]
    from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
        read_approval_summary,
    )
    try:
        evidence = read_approval_summary(planner, approval)
    except (KeyError, TypeError, ValueError, OSError, PlannerError) as error:
        raise PlannerError('PREVIOUS_MODEL_EVIDENCE_INVALID', 'Нужен полный сохранённый допуск прежней модели') from error
    keys = ("configuration", "metrics", "versions", "model_hash", "dataset_hash")
    if (any(evidence.get(key) != approval.get(key) for key in keys)
            or evidence["model_hash"] != previous.contract["weights_sha256"]
            or evidence["dataset_hash"] != previous.contract["training_dataset_id"]
            or evidence["configuration"].get("role", "l2") != role
            or not evidence["metrics"].get("passed") or not evidence["metrics"].get("gates")
            or not all(evidence["metrics"]["gates"].values())):
        raise PlannerError("PREVIOUS_MODEL_EVIDENCE_INVALID", "Повреждён прежний допуск модели")
    # Старые версии software допустимы: обе модели повторно оцениваются текущим
    # L2–L4. Их прежние численные результаты в новое сравнение не переносятся.
    configuration["previous_model_entry"] = previous.name
    search_keys = ("learned_outer", "generations", "population") if role == "l1" else ("inference",)
    configuration["previous_production"] = {"status": "selected", "role": role, "entry": previous.name,
        "weights_sha256": previous.contract["weights_sha256"], "training_dataset_id": previous.contract["training_dataset_id"],
        "approval_ref": approval["results_ref"],
        "approved_configuration": {key: deepcopy(evidence["configuration"][key]) for key in search_keys}}
    return previous


def verify_holdouts(planner, previous, dataset, records):
    """Для dataset revision требовать неизменённые test refs и семейные splits."""
    if previous.contract["training_dataset_id"] == dataset.manifest["dataset_id"]:
        return
    prior = next((item for item in planner.project.get_all().values() if isinstance(item, DatasetManifest)
                  and item.manifest.get("dataset_id") == previous.contract["training_dataset_id"]), None)
    if prior is None:
        raise PlannerError("PREVIOUS_DATASET_REQUIRED", "Нужен dataset предыдущей модели для проверки holdouts")
    if read_json(planner, by_role(prior, "dataset-manifest")) != prior.manifest:
        raise PlannerError("PREVIOUS_DATASET_INVALID", "Сохранённый manifest прежнего dataset изменён")
    pending = {row["instance_id"]: row for row in records}
    for row in iter_records(planner, by_role(prior, "instances-index")):
        if row["instance_id"] not in pending:
            continue
        current = pending[row["instance_id"]]
        if (row["split"] != current["split"] or row["family_id"] != current["family_id"]
                or prior.manifest["family_splits"].get(row["family_id"]) != current["split"]
                or row["reference"]["sha256"] != current["instance_ref"]["sha256"]):
            raise PlannerError("PREVIOUS_HOLDOUT_MISMATCH", "Test instance изменён или не был holdout предыдущей модели")
        del pending[row["instance_id"]]
    if pending:
        raise PlannerError("PREVIOUS_HOLDOUT_MISMATCH", "Сравнение требует общие закреплённые test/OOD instances")


def run_previous(planner, previous, dataset, records, configuration, directory):
    """Один прогретый прежний bundle; отдельные method checkpoints и raw artifacts."""
    if previous is None:
        return {"status": "not_available", "reason": "no_previous_production_for_role_and_scenario"}
    from planner.plugins.training.graph_transformer.data.production import control_progress
    from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
    verify_holdouts(planner, previous, dataset, records)
    from planner.plugins.training.graph_transformer.inference.engine import ModelBundle
    started = time.monotonic()
    bundle = ModelBundle(planner, previous)
    loading = time.monotonic() - started
    approved = configuration["previous_production"]["approved_configuration"]
    for index, record in enumerate(records):
        control_progress(planner, stage="previous_production_benchmark", completed=index, total=len(records))
        intent = restore_intent(read_json(planner, record["instance_ref"]))
        path = safe_path(directory, record["instance_id"] + "/previous")
        path.mkdir(parents=True, exist_ok=True)
        if configuration.get("role") == "l1":
            from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
                run_method,
            )
            config = {**configuration, **{key: deepcopy(approved[key]) for key in ("learned_outer", "generations", "population")}}
            record["previous"] = run_method(planner, previous, bundle, intent,
                configuration["variables_by_family"][record["family_id"]], config, path, "learned")
        else:
            checkpoint = path / "method-result.json"
            if checkpoint.exists():
                record["previous"] = json.loads(checkpoint.read_text())
                continue
            from planner.plugins.training.graph_transformer.evaluation.benchmark import run_method
            record["previous"] = run_method(planner, previous, bundle, intent, approved, "previous")
            atomic_json(checkpoint, record["previous"])
    return {"status": "evaluated", "entry": previous.name, "weights_sha256": previous.contract["weights_sha256"],
            "cold_model_loading_s": loading, "settings": "previous_approved_settings",
            "order": "previous_after_candidate; timing_is_descriptive_no_speed_gate_against_previous"}


def regression_metrics(records, ranking, definitions, configuration, report):
    """Новые отказы/critical objectives запрещены независимо от выигрыша времени."""
    if report["status"] != "evaluated":
        return report
    l1 = configuration.get("role") == "l1"
    rows = [{**row, "classical" if l1 else "gds": row["previous"]} for row in records]
    if l1:
        from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
            outer_metrics,
        )
        metrics = outer_metrics(rows, ranking, definitions, configuration)
    else:
        from planner.plugins.training.graph_transformer.evaluation.benchmark import benchmark_metrics
        metrics = benchmark_metrics(rows, ranking, definitions, configuration)
    from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import OUTER, PREVIOUS
    required = PREVIOUS | (OUTER - {"complete_pair_timing"}) if l1 else PREVIOUS
    gates = {key: value for key, value in metrics["gates"].items() if key in required or key.startswith("objective:")}
    return {**report, "gates": gates, "passed": all(gates.values()), "intervals": metrics["intervals"],
            "algorithms": metrics["algorithms"], "by_problem_size": metrics["by_problem_size"],
            "baseline_label_in_metrics": "gds", "baseline_meaning": "previous_production_model"}


def _compare_pairs(planner, entry, bundle, dataset, config, limits, directory):
    """Одни входы и порядок запуска для обоих методов каждой роли."""
    from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
    from planner.plugins.training.graph_transformer.data.production import control_progress
    from planner.plugins.training.graph_transformer.evaluation.approval import objective_definitions

    outer = config.get("role") == "l1"
    if outer:
        from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import run_method, validate_configuration
    else:
        from planner.plugins.training.graph_transformer.evaluation.benchmark import run_method
    baseline = "classical" if outer else "gds"
    records, definitions, counts = [], {}, defaultdict(int)
    for row in iter_records(planner, by_role(dataset, "instances-index")):
        split = row["split"]
        if split not in limits or counts[split] >= limits[split]:
            continue
        instance = read_json(planner, row["reference"])
        intent = restore_intent(instance)
        current = objective_definitions(intent.scenario)
        if outer:
            validate_configuration(config, current)
            if row["family_id"] not in config["variables_by_family"]:
                raise PlannerError("BENCHMARK_CONFIG_INVALID", "Не заданы переменные для test/OOD family", family=row["family_id"])
        elif set(current) != set(config["objective_absolute_tolerance"]):
            raise PlannerError("BENCHMARK_OBJECTIVES_MISMATCH", "Укажите допуски для всех критериев контрольной выборки")
        if definitions and definitions != current:
            raise PlannerError("BENCHMARK_OBJECTIVES_MISMATCH", "Единицы и определения критериев должны совпадать между семействами")
        definitions = current
        checkpoint = safe_path(directory, row["instance_id"] + ".json")
        if not outer and checkpoint.exists():
            record = json.loads(checkpoint.read_text())
        else:
            record = {key: row[key] for key in ("instance_id", "family_id", "split")}
            record.update(seed=intent.seed, instance_ref=row["reference"], n_goals=len(intent.goals.get_all()),
                          n_nodes=len(instance["graph"]["node_features"]))
            # Чередуем порядок по seed, чтобы прогрев не всегда доставался одному методу.
            record["execution_order"] = [baseline, "learned"] if intent.seed % 2 else ["learned", baseline]
            for method in record["execution_order"]:
                if outer:
                    control_progress(planner, stage="outer_benchmark", completed=len(records), method=method)
                    record[method] = run_method(planner, entry, bundle, intent, config["variables_by_family"][row["family_id"]],
                                                config, safe_path(directory, row["instance_id"] + "/" + method), method)
                else:
                    record[method] = run_method(planner, entry, bundle, intent, config, method)
            atomic_json(checkpoint, record)
        records.append(record)
        counts[split] += 1
        if not outer:
            control_progress(planner, stage="benchmark", completed=len(records), total=config["max_instances"])
        if all(counts[key] >= limit for key, limit in limits.items()):
            break
    return records, definitions


def benchmark_model(planner, entry, dataset, configuration):
    """Проверить настройки, сравнить методы и опубликовать результат для L1 или L2."""
    from planner.plugins.training.graph_transformer.evaluation import benchmark, model_diagnostics
    from planner.plugins.training.graph_transformer.evaluation.approval import benchmark_role
    from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import publish_summary

    require_storage(planner)
    contract, manifest, config = entry.contract, dataset.manifest, deepcopy(configuration)
    outer = benchmark_role(config) == "l1"
    if outer:
        from planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
            outer_metrics as measure, validate_configuration,
        )
        from planner.plugins.outer.optimization.learned import outer_search_contract
        validate_configuration(config)
        if entry.state in ("REJECTED", "RETIRED"):
            raise PlannerError("MODEL_ENTRY_REQUIRED", "Выберите активную модель")
        variables = [variable for items in config["variables_by_family"].values() for variable in items]
        config["search_contract"] = outer_search_contract(config["learned_outer"], variables, config)
        limits = config["split_limits"]
    else:
        limits = benchmark.split_limits(config)
        measure = benchmark.benchmark_metrics
    config["diagnostics"] = model_diagnostics.diagnostic_configuration(config)
    previous = prepare_previous(planner, entry, dataset, config)
    if manifest["dataset_id"] != contract["training_dataset_id"]:
        raise PlannerError("BENCHMARK_DATASET_MISMATCH", "Выберите набор данных, на котором обучали модель")
    if "simulator_value_training" not in contract["trained_stages"]:
        raise PlannerError("MODEL_HEAD_UNTRAINED", "Обучите модель на измеренных результатах симуляции")
    versions = software_manifest(planner=planner)
    identity = digest({"model": contract["weights_sha256"], "dataset": manifest["dataset_id"], "config": config, "versions": versions})
    prefix = "outer-benchmark" if outer else "benchmark"
    directory = planner.run_directory / (prefix + "-" + identity[:24])
    directory.mkdir(exist_ok=True)
    from planner.plugins.training.graph_transformer.inference.engine import ModelBundle
    started = time.monotonic()
    bundle = ModelBundle(planner, entry)
    loading = time.monotonic() - started
    records, definitions = _compare_pairs(planner, entry, bundle, dataset, config, limits, directory)
    ranking = benchmark.ranking_benchmark(planner, bundle, dataset, config)
    diagnostics = model_diagnostics.evaluate_model_diagnostics(planner, bundle, dataset, config, directory=directory)
    del bundle  # Освободить память перед загрузкой предыдущей модели.
    comparison = run_previous(planner, previous, dataset, records, config, directory)
    metrics = measure(records, ranking, definitions, config)
    metrics["model_diagnostics"] = diagnostics
    metrics["previous_production"] = regression_metrics(records, ranking, definitions, config, comparison)
    methods = ["classical" if outer else "gds", "learned"]
    if previous is not None:
        methods.append("previous")
        metrics["gates"]["previous_production_noninferiority"] = metrics["previous_production"]["passed"]
    metrics["gates"]["measured_model_diagnostics"] = diagnostics["measured_test_family_coverage"]
    metrics["gates"]["complete_gds_diagnostics"] = bool(records) and all(
        (not outer or row[method].get("cost_complete", False)) and row[method].get("gds", {}).get("native_counts_complete", False)
        for row in records for method in methods)
    metrics["passed"] = all(metrics["gates"].values())
    metrics["cold_model_loading_s"] = loading
    evidence = {"records": records, "metrics": metrics, "versions": versions, "configuration": config,
                "objective_definitions": definitions, "model_hash": contract["weights_sha256"], "dataset_hash": manifest["dataset_id"]}
    reference = publish_json(planner, prefix + "-results", evidence)
    summary_ref = publish_summary(planner, evidence, reference)
    return BenchmarkRun(name=directory.name, model_hash=evidence["model_hash"], dataset_hash=evidence["dataset_hash"],
                        configuration=config, metrics=metrics, records=records, artifacts=[reference, summary_ref],
                        provenance={"versions": versions, "results_ref": reference.to_dict(), "objective_definitions": definitions})
