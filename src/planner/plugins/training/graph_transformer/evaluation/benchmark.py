"""Независимое сравнение learned L2 и GDS на закреплённых test/OOD families.

Сравниваются исходы L3/L4 на одинаковых instances/seeds. Confidence intervals
строятся по семейным средним, чтобы restarts одного family не считались
независимыми научными наблюдениями. Критерии допуска задаются до benchmark.
"""

import math
import time
from collections import defaultdict

import numpy as np

from planner.runtime.provenance import software_manifest
from planner.domain import BenchmarkRun
from planner.domain.objectives import objective_units
from planner.errors import PlannerError
from planner.operations.workflow import configured_science, objective_values
from planner.physics.statistics.statistics import binomial_interval, family_interval
from planner.plugins.scheduler.optimization.statistics import measure_gds, sum_gds
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    read_json,
    require_storage,
)
from planner.plugins.training.graph_transformer.data.production import control_progress, restore_plan
from planner.plugins.training.graph_transformer.environment.runtime import (
    native_calls,
    runtime_scheduler,
)
from planner.plugins.training.graph_transformer.metrics.execution_metrics import (
    execution_summary,
    measured_outcomes,
    search_flag,
    size_strata,
)
from planner.storage.local_project_store import atomic_json, digest, safe_path


class CountingTwin:
    """Считать реальные SOAP prefix/full calls, включая финальные проверки GDS."""

    def __init__(self, twin):
        self.twin, self.calls = twin, 0

    @property
    def __wrapped__(self):
        """Стандартная ссылка на измеряемую модель для проверки совместимости L2."""
        return self.twin

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, 'twin'), name)

    def simulate_nominal(self, *args, **kwargs):
        self.calls += 1
        return self.twin.simulate_nominal(*args, **kwargs)

    def provenance_inputs(self):
        """Измерительная обёртка сохраняет зависимости исходного twin, без calls."""
        from planner.runtime.implementation import implementation_manifest
        result = {"implementation": implementation_manifest(type(self.twin))}
        if hasattr(self.twin, "provenance_inputs"):
            result["inputs"] = self.twin.provenance_inputs()
        return result


def evaluate_plan(planner, plan, seed, twin, *, requested_goal_ids=None):
    """Научные objectives только из реально исполненного плана, ошибки сохраняются."""
    output = {"structural_feasible": plan.status == "FEASIBLE", "simulation_success": None,
              "objectives": None, "plan_ref": publish_json(planner, "benchmark-plan", plan.to_dict()).to_dict(),
              "violations": [v.to_dict() for v in plan.violations], "gds": plan.diagnostics.get("gds_counters"),
              "execution_summary": execution_summary(plan, None, requested_goal_ids=requested_goal_ids)}
    if plan.status != "FEASIBLE":
        return output
    try:
        execution = twin.simulate_nominal(plan, seed)
    except Exception as error:
        if planner.control is not None:
            planner.control()
        return {**output,'error_stage':'L3','error':str(error)}
    output["simulation_success"] = execution.success
    output["execution_summary"] = execution_summary(plan, execution, requested_goal_ids=requested_goal_ids)
    output["violations"] += [v.to_dict() for v in execution.feedback.violations]
    output["execution_ref"] = publish_json(planner, "benchmark-execution", execution.to_dict()).to_dict()
    if execution.success:
        from planner.runtime.science import run_science
        try:
            observation, scientific = configured_science(planner.registry, plan.scenario)
            science = (run_science(scientific, 'infer', run_science(observation, 'generate', execution, seed=seed))
                       if scientific is not None else None)
        except Exception as error:
            if planner.control is not None:
                planner.control()
            return {**output,'error_stage':'L4','error':str(error)}
        if science is not None:
            output["science_metrics"] = science.metrics
            output['science_ref'] = publish_json(planner, 'benchmark-science', science.to_dict()).to_dict()
            status = getattr(scientific, 'evaluation_status', lambda scenario, result: {})(plan.scenario, science)
            if status.get('feasibility_reason'):
                output['science_status'] = status
                return output
        robustness = {}
        if plan.scenario.config.get("robustness"):
            from planner.runtime.fidelity import assess_configuration
            from planner.runtime.registry import EngineRegistry
            registry = EngineRegistry(plugins=planner.registry.application_plugins())
            registry.engines = dict(planner.registry.engines)
            registry.engines[("twin", twin.spec.plugin_id)] = twin
            robustness = assess_configuration(plan, registry, plan.scenario.config["robustness"], control=planner.control)
            output["robustness_ref"] = publish_json(planner, "benchmark-robustness", robustness).to_dict()
        output["objectives"] = objective_values(plan, science, execution, robustness,
                                                 observation=observation, plugins=planner.registry.application_plugins())
        output["objective_units"] = objective_units(plan.scenario)
    return output


def benchmark_model(planner, entry, dataset, configuration):
    """Сохранять каждую пару запусков; повторный запрос продолжает exact benchmark."""
    from planner.plugins.training.graph_transformer.evaluation.model_diagnostics import (
        diagnostic_configuration,
        evaluate_model_diagnostics,
    )
    from planner.plugins.training.graph_transformer.evaluation.production_comparison import (
        prepare_previous,
        regression_metrics,
        run_previous,
    )
    from planner.plugins.training.graph_transformer.inference.engine import (
        ModelBundle,
        infer_schedule,
    )
    require_storage(planner)
    contract, manifest, config = entry.contract, dataset.manifest, dict(configuration)
    from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import (
        minimum_feasibility,
    )
    minimum_feasibility(config)
    config["diagnostics"] = diagnostic_configuration(config)
    previous = prepare_previous(planner, entry, dataset, config)
    if manifest["dataset_id"] != contract["training_dataset_id"]:
        raise PlannerError("BENCHMARK_DATASET_MISMATCH", "Используйте test/OOD split закреплённого training manifest")
    if "simulator_value_training" not in contract["trained_stages"]:
        raise PlannerError("MODEL_HEAD_UNTRAINED", "Benchmark готовности требует policy и measured value stages")
    if not 0 < config["confidence"] < 1 or not 2 <= config["minimum_test_families"] <= config["max_instances"] <= 100000:
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Неверные confidence/family/instance budgets")
    if not 0 <= config["maximum_failure_increase"] <= 1 or not 0 <= config["minimum_cost_reduction"] < 1:
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Неверные пороги failure/cost")
    if not 0 < config["minimum_ranking_gain"] < .5:
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Ranking gain над случайным выбором должен лежать в (0,0.5)")
    tolerances = config["objective_absolute_tolerance"]
    if not tolerances or any(not math.isfinite(value) or value < 0 for value in tolerances.values()):
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Задайте неотрицательные допуски objectives в их физических единицах")
    versions = software_manifest(planner=planner)
    identity = digest({"model": contract["weights_sha256"], "dataset": manifest["dataset_id"], "config": config, "versions": versions})
    directory = planner.run_directory / ("benchmark-" + identity[:24])
    directory.mkdir(exist_ok=True)
    loading = time.monotonic()
    bundle = ModelBundle(planner, entry)
    loading = time.monotonic() - loading
    records, directions, split_counts = [], {}, defaultdict(int)
    split_limits = config.get("split_limits", {"test": max(1, config["max_instances"] * 3 // 4),
                                               "ood_test": max(1, config["max_instances"] // 4)})
    if (set(split_limits) != {"test", "ood_test"} or min(split_limits.values()) < 1 or
            sum(split_limits.values()) > config["max_instances"]):
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Задайте положительные test/OOD quotas внутри max_instances")
    for row in iter_records(planner, by_role(dataset, "instances-index")):
        if row["split"] not in ("test", "ood_test"):
            continue
        if len(records) >= config["max_instances"]:
            break
        if split_counts[row["split"]] >= split_limits[row["split"]]:
            continue
        instance = read_json(planner, row["reference"])
        from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
        intent = restore_intent(instance)
        definitions = {item["name"]: item for item in intent.scenario.config.get("objectives", [])}
        if set(definitions) != set(tolerances):
            raise PlannerError("BENCHMARK_OBJECTIVES_MISMATCH", "Допуски должны точно соответствовать objectives всех test instances")
        for name, definition in definitions.items():
            signature = {key: definition.get(key) for key in ("source", "metric", "direction", "unit", "reduction", "bound")}
            if name in directions and directions[name] != signature:
                raise PlannerError("BENCHMARK_OBJECTIVES_MISMATCH", "Одна метрика имеет разные определения/единицы в families")
            directions[name] = signature
        checkpoint = safe_path(directory, row["instance_id"] + ".json")
        if checkpoint.exists():
            import json
            record = json.loads(checkpoint.read_text())
        else:
            record = {"instance_id": row["instance_id"], "family_id": row["family_id"], "split": row["split"],
                      "instance_ref": row["reference"], "seed": intent.seed,
                      "n_goals": len(intent.goals.get_items()), "n_nodes": len(instance["graph"]["node_features"]) if "graph" in instance else None}
            # Меняем порядок baseline/learned по seed, чтобы прогрев не всегда
            # доставался одному алгоритму. Cold model loading учитывается отдельно.
            order = ("gds", "learned") if intent.seed % 2 else ("learned", "gds")
            record["execution_order"] = list(order)
            for method in order:
                twin = planner.registry.resolve("twin", intent.scenario)
                counting = CountingTwin(twin)
                scheduler = runtime_scheduler(planner, intent.scenario, twin=counting)
                native_calls(planner, intent.scenario, counting)  # Проверить контракт счётчика до исполнения.
                started = time.monotonic()
                with measure_gds("complete_L2_benchmark_method") as counters:
                    try:
                        plan = (scheduler.plan(intent) if method == "gds" else
                                infer_schedule(planner, entry, intent, config["inference"], bundle=bundle, scheduler=scheduler, benchmark=True))
                        outcome = evaluate_plan(planner, plan, intent.seed, counting,
                                                requested_goal_ids=[goal.name for goal in intent.goals.get_items()
                                                                    if not goal.parameters.get("generated_transition")])
                        outcome["search"] = plan.diagnostics.get("learned")
                    except Exception as error:
                        if planner.control is not None:
                            planner.control()
                        outcome = {"structural_feasible": None, "simulation_success": None, "objectives": None, "error": str(error),
                                   "execution_summary": execution_summary(intent, None)}
                outcome["gds"] = counters.result()
                outcome["wall_s"] = time.monotonic() - started
                outcome["full_native_calls"] = native_calls(planner, intent.scenario, counting)
                outcome['twin_calls'] = counting.calls
                outcome['baseline_engine'] = scheduler.spec.to_dict()
                record[method] = outcome
            atomic_json(checkpoint, record)
        records.append(record)
        split_counts[row["split"]] += 1
        control_progress(planner, stage="benchmark", completed=len(records), total=config["max_instances"])
    ranking = ranking_benchmark(planner, bundle, dataset, config)
    diagnostics = evaluate_model_diagnostics(planner, bundle, dataset, config, directory=directory)
    del bundle  # Прежние веса загружаются отдельно, без второго encoder в RAM.
    comparison = run_previous(planner, previous, dataset, records, config, directory)
    metrics = benchmark_metrics(records, ranking, directions, config)
    metrics["model_diagnostics"] = diagnostics
    metrics["previous_production"] = regression_metrics(records, ranking, directions, config, comparison)
    if previous is not None:
        metrics["gates"]["previous_production_noninferiority"] = metrics["previous_production"]["passed"]
    metrics["gates"]["measured_model_diagnostics"] = metrics["model_diagnostics"]["measured_test_family_coverage"]
    metrics["gates"]["complete_gds_diagnostics"] = bool(records) and all(
        row[method]["gds"]["native_counts_complete"] for row in records for method in (("gds", "learned", "previous") if previous else ("gds", "learned")))
    metrics["passed"] = all(metrics["gates"].values())
    metrics["cold_model_loading_s"] = loading
    evidence = {"records": records, "metrics": metrics, "versions": versions,
                              "configuration": config, "model_hash": contract["weights_sha256"], "dataset_hash": manifest["dataset_id"],
                              "objective_definitions": directions}
    result_ref = publish_json(planner, "benchmark-results", evidence)
    from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
        publish_summary,
    )
    summary_ref = publish_summary(planner, evidence, result_ref)
    return BenchmarkRun(name="benchmark-" + identity[:24], model_hash=contract["weights_sha256"], dataset_hash=manifest["dataset_id"],
                        configuration=config, metrics=metrics, records=records, artifacts=[result_ref, summary_ref],
                        provenance={"versions": versions, "results_ref": result_ref.to_dict(), "objective_definitions": directions})


def ranking_benchmark(planner, bundle, dataset, configuration):
    """Оценивать измеренные Pareto pairs unseen test families; tie даёт 0.5 accuracy."""
    from planner.plugins.training.graph_transformer.inference.engine import (
        preference_score,
        value_prediction,
    )
    scores, count = defaultdict(list), 0
    limit = int(configuration["max_ranking_pairs"])
    if not 1 <= limit <= 100000:
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Неверный бюджет ranking pairs")
    for pair in iter_records(planner, by_role(dataset, "ranking-index")):
        if pair["split"] != "test":
            continue
        if count >= limit:
            break
        predictions, family = [], None
        for role in ("better_ref", "worse_ref"):
            episode = read_json(planner, pair[role])
            record = read_json(planner, episode["plan_ref"])
            instance, intent, plan = restore_plan(planner, record)
            graph = instance["graph"]
            # OOD prediction не выдаёт молчаливый embedding неизвестного типа.
            inference = configuration["learned_outer"] if configuration.get("role") == "l1" else configuration["inference"]
            if bundle.ood(graph, range_tolerance=inference.get("ood_range_tolerance", 0.))["detected"]:
                predictions = []
                break
            prediction = value_prediction(bundle, intent, plan, graph, role="l1_values" if configuration.get("role") == "l1" else "l2_values", plugins=planner.registry.application_plugins())
            weights = configuration["ranking_preference"]
            predictions.append(preference_score(prediction, weights, pair["directions"]))
            family = episode["family_id"]
        if len(predictions) == 2:
            scores[family].append(1. if predictions[0] > predictions[1] else 0. if predictions[0] < predictions[1] else .5)
            count += 1
    return {"family_accuracy": {family: float(np.mean(values)) for family, values in scores.items()}, "pairs": count}


def benchmark_metrics(records, ranking, definitions, configuration):
    """Gates фиксированы конфигурацией; отсутствие данных означает непрохождение."""
    test = [row for row in records if row["split"] == "test"]
    ood = [row for row in records if row["split"] == "ood_test"]
    groups = defaultdict(list)
    for row in test:
        groups[row["family_id"]].append(row)
    # Одновременные интервалы для objectives/failure/cost/ranking: Bonferroni.
    comparisons = 2 if configuration.get("previous_production", {}).get("status") == "selected" else 1
    confidence = 1 - (1 - configuration["confidence"]) / ((len(definitions) + 4) * comparisons)
    samples = {"failure_increase": [], "relative_cost_reduction": [], **{name: [] for name in definitions}}
    for rows in groups.values():
        def failed(method, row):
            value = row[method]
            return not (value.get("structural_feasible") and value.get("simulation_success") and value.get("objectives") is not None)
        samples["failure_increase"].append(float(np.mean([int(failed("learned", row)) - int(failed("gds", row)) for row in rows])))
        samples["relative_cost_reduction"].append(float(np.mean([1 - row["learned"]["wall_s"] / max(row["gds"]["wall_s"], 1e-12) for row in rows])))
        for name, definition in definitions.items():
            paired = [row for row in rows if not failed("gds", row) and not failed("learned", row)]
            if len(paired) != len(rows):
                continue  # отсутствующие objectives не подставляются нулями
            sign = 1 if definition["direction"] == "max" else -1
            samples[name].append(float(np.mean([sign * (row["learned"]["objectives"][name] - row["gds"]["objectives"][name]) for row in paired])))
    intervals = {name: family_interval(values, confidence) for name, values in samples.items()}
    regressions = sum(any(row["gds"].get("structural_feasible") and row["gds"].get("simulation_success") is True
                          and not (row["learned"].get("structural_feasible") and row["learned"].get("simulation_success") is True)
                          for row in rows) for rows in groups.values())
    # Верхняя граница вероятности нового отказа по семействам. Даже ноль
    # наблюдаемых отказов не даёт нулевого upper bound на конечной выборке.
    intervals["new_failure_probability"] = {"families": len(groups), "events": regressions,
        "interval": binomial_interval(regressions, len(groups), confidence) if groups else None,
        "method": "clopper_pearson_family_regression_event", "confidence": confidence}
    intervals["ranking_accuracy"] = family_interval(list(ranking["family_accuracy"].values()), confidence)
    minimum = configuration["minimum_test_families"]

    def lower_pass(name, threshold):
        value = intervals[name]
        return value["families"] >= minimum and value["interval"] is not None and value["interval"][0] >= threshold

    failure = intervals["new_failure_probability"]
    gates = {"enough_test_families": len(groups) >= minimum,
             "no_observed_hidden_physical_failure": not any(row["gds"].get("simulation_success") is True and row["learned"].get("simulation_success") is not True for row in test),
             "failure_noninferiority": failure["families"] >= minimum and failure["interval"] is not None and failure["interval"][1] <= configuration["maximum_failure_increase"],
             "cost_improvement": lower_pass("relative_cost_reduction", configuration["minimum_cost_reduction"]) and
                                 intervals['relative_cost_reduction']['interval'][0] > 0,
             "uses_learned_planning": any(search_flag(row["learned"], "fallback", "used") is False for row in test),
             "ranking_useful": lower_pass("ranking_accuracy", .5 + configuration["minimum_ranking_gain"]),
             "ood_fallback": bool(ood) and all(search_flag(row["learned"], "ood", "detected") is True and
                                                 search_flag(row["learned"], "fallback", "used") is True for row in ood)}
    for name in definitions:
        gates["objective:" + name] = lower_pass(name, -configuration["objective_absolute_tolerance"][name])
    algorithms = {}
    for method in ("gds", "learned"):
        values = [row[method] for row in test]
        algorithms[method] = {"instances": len(values),
            "structural_feasible_count": sum(value.get('structural_feasible') is True for value in values),
            "structural_feasible_fraction": sum(v.get('structural_feasible') is True for v in values)/len(values) if values else None,
            "structural_unknown_count": sum(v.get('structural_feasible') is None for v in values),
            "physical_success_fraction": float(np.mean([value.get("simulation_success") is True for value in values])) if values else None,
            "wall_time_p50_s": float(np.median([value["wall_s"] for value in values])) if values else None,
            "wall_time_p95_s": float(np.percentile([value["wall_s"] for value in values], 95)) if values else None,
            "full_native_calls": sum(value["full_native_calls"] for value in values),
            "measured_execution": measured_outcomes(values), "gds_search": sum_gds(values)}
    if configuration.get('role', 'l2') == 'l2':
        from planner.plugins.training.graph_transformer.evaluation.benchmark_gates import (
            minimum_feasibility,
        )
        threshold = minimum_feasibility(configuration)
        gates['structural_feasibility'] = bool(test) and algorithms['learned']['structural_feasible_fraction'] >= threshold
    return {"gates": gates, "passed": all(gates.values()), "intervals": intervals, "test_families": len(groups),
            "test_instances": len(test), "ood_instances": len(ood), "ranking_pairs": ranking["pairs"],
            "algorithms": algorithms,
            "by_problem_size": size_strata(records, ("gds", "learned")),
            "ood_algorithms": {method: measured_outcomes(row[method] for row in ood) for method in ("gds", "learned")},
            "fallback_count": sum(search_flag(row["learned"], "fallback", "used") is True for row in records),
            "all_fallback": bool(test) and all(search_flag(row["learned"], "fallback", "used") is True for row in test),
            "native_calls": {method: sum(row[method]["full_native_calls"] for row in records) for method in ("gds", "learned")},
            "statistical_unit": "instance_family", "multiple_comparisons": "Bonferroni", "baseline_comparisons": comparisons,
            "cost_scope": "warm_model_end_to_end_wall_clock_including_fallback_and_final_validation"}
