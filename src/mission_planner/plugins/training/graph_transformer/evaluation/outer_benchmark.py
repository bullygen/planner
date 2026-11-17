"""Парное сравнение learned L1 и classical NSGA на test/OOD families.

Все сценарии используют свои L2–L4 через MissionPlanner.evaluate. Здесь нет
физических эвристик: фронты содержат только измеренные objectives. Масштабы,
reference point и допуски задаются до запуска и входят в identity benchmark.
"""

import json
import math
import time
from collections import defaultdict
from copy import deepcopy

import numpy as np
from pymoo.indicators.hv import HV

from mission_planner.app.provenance import software_manifest
from mission_planner.domain import BenchmarkRun, ScheduleCandidate, TwinRunResult
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.learned import (
    LearnedOuterOptimizer,
    outer_search_contract,
    validate_learned_configuration,
)
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer as OuterOptimizer
from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
from mission_planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
    require_storage,
)
from mission_planner.plugins.training.graph_transformer.data.production import control_progress
from mission_planner.plugins.training.graph_transformer.environment.runtime import (
    native_calls,
    runtime_scheduler,
)
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import (
    CountingTwin,
    benchmark_metrics,
    ranking_benchmark,
)
from mission_planner.plugins.training.graph_transformer.evaluation.model_diagnostics import (
    diagnostic_configuration,
    evaluate_model_diagnostics,
)
from mission_planner.plugins.training.graph_transformer.metrics.execution_metrics import (
    ExecutionAccumulator,
    execution_summary,
)
from mission_planner.storage.local_project_store import atomic_json, digest, safe_path

HV_NAME = "benchmark:hypervolume"


def front_summary(front, definitions, configuration):
    """HV pymoo с фиксированными единицами/масштабами; extrema не выбирают победителя."""
    names = list(definitions)
    scales = np.asarray([configuration["hypervolume"]["scales"][name] for name in names], dtype=float)
    signs = np.asarray([1. if definitions[name]["direction"] == "min" else -1. for name in names])
    reference = np.asarray([configuration["hypervolume"]["reference_point"][name] for name in names]) * signs / scales
    values = np.asarray([[point["objectives"][name] for name in names] for point in front], dtype=float).reshape((-1, len(names)))
    if not np.isfinite(values).all():
        raise PlannerError("BENCHMARK_NONFINITE", "Фронт содержит неконечные objectives")
    score = values * signs / scales
    result = {name: float((min if definitions[name]["direction"] == "min" else max)(values[:, index]))
              for index, name in enumerate(names)} if len(values) else {}
    result[HV_NAME] = float(HV(ref_point=reference).do(score)) if len(values) else 0.
    return result, int(np.sum(np.any(score > reference, axis=1)))


def front_covered(baseline, learned, definitions, tolerances):
    """Каждая baseline точка покрывается одним learned решением в заданных допусках.

Проверка в физических единицах по всем координатам одновременно. Компенсация
потери критической метрики улучшением другой координаты не разрешается.
"""
    return bool(baseline) and all(any(all(
        (point["objectives"][name] - reference["objectives"][name]) * (1 if spec["direction"] == "min" else -1)
        <= tolerances[name] for name, spec in definitions.items()) for point in learned) for reference in baseline)


def outer_metrics(records, ranking, definitions, configuration):
    """Семейные paired intervals общие с L2; роль и смысл исходов указаны явно."""
    extended = {**definitions, HV_NAME: {"direction": "max", "unit": "1", "source": "benchmark", "metric": "hypervolume"}}
    config = {**configuration, "objective_absolute_tolerance": {
        **configuration["objective_absolute_tolerance"], HV_NAME: configuration["hypervolume"]["absolute_tolerance"]}}
    rows = []
    for record in records:
        row = {key: record[key] for key in ("family_id", "split")}
        row.update(n_goals=record.get("n_goals"), n_nodes=record.get("n_nodes"))
        for method, label in (("classical", "gds"), ("learned", "learned")):
            value = record[method]
            objectives, _ = front_summary(value["front"], definitions, configuration)
            row[label] = {**value, "structural_feasible": bool(value["front"]),
                          "simulation_success": bool(value["front"]) and not value.get("false_feasible", 0),
                          "objectives": objectives if value["front"] else None,
                          "search": {"fallback": {"used": bool(value.get("fallback"))},
                                     "ood": {"detected": value.get("fallback") in ("L1_INPUT_OOD", "L1_CANDIDATE_OOD")}}}
        rows.append(row)
    result = benchmark_metrics(rows, ranking, extended, config)
    test = [row for row in records if row["split"] == "test"]
    result["gates"].update(
        uses_learned_planning=any(row["learned"].get("screening_rounds", 0) > 0 for row in test),
        complete_pair_timing=bool(test) and all(row[method].get("cost_complete", False) for row in test for method in ("classical", "learned")),
        all_classical_fronts_covered=bool(test) and all(front_covered(row["classical"]["front"], row["learned"]["front"], definitions,
                                                configuration["objective_absolute_tolerance"]) for row in test),
        all_retained_plans_physically_checked=all(not row[method].get("false_feasible", 0) for row in records for method in ("classical", "learned")))
    result["passed"] = all(result["gates"].values())
    result.update(role="l1", baseline="classical_pymoo_with_gds_and_scenario_l3_l4",
                  outcome_unit="nonempty_physically_validated_pareto_front",
                  hypervolume=configuration["hypervolume"], critical_coverage="componentwise_absolute_tolerances",
                  cold_model_loading_scope="reported_separately_not_amortized")
    return result


def validate_configuration(configuration, definitions=None):
    """Никаких подгоняемых после просмотра фронта масштабов или порогов."""
    config = configuration
    try:
        for key in ("minimum_test_families", "max_instances", "max_ranking_pairs", "generations", "population"):
            if type(config[key]) is not int or config[key] < 1:
                raise ValueError(key)
        if not 2 <= config["minimum_test_families"] <= config["max_instances"] <= 100000 or config["population"] < 4:
            raise ValueError("budgets")
        if not 0 < config["confidence"] < 1 or not 0 <= config["maximum_failure_increase"] <= 1:
            raise ValueError("confidence")
        if not 0 <= config["minimum_cost_reduction"] < 1 or not 0 < config["minimum_ranking_gain"] < .5:
            raise ValueError("gates")
        quotas = config["split_limits"]
        if set(quotas) != {"test", "ood_test"} or any(type(n) is not int or n < 1 for n in quotas.values()) or sum(quotas.values()) > config["max_instances"]:
            raise ValueError("quotas")
        if not config.get("variables_by_family") or not isinstance(config["variables_by_family"], dict):
            raise ValueError("variables_by_family")
        for family, variables in config["variables_by_family"].items():
            if not isinstance(family, str) or not isinstance(variables, list) or not variables:
                raise ValueError("variables")
            for variable in variables:
                if (not isinstance(variable, dict) or variable.get("kind") not in ("preferred_start", "duration")
                        or not isinstance(variable.get("goal_id"), str) or len(variable["bounds"]) != 2
                        or any(type(value) not in (int, float) or not math.isfinite(value) for value in variable["bounds"])
                        or variable["bounds"][0] >= variable["bounds"][1]):
                    raise ValueError("variable")
        options = config["learned_outer"]
        validate_learned_configuration(options, require_screening=True, error_code='BENCHMARK_CONFIG_INVALID')
        if definitions is not None:
            from mission_planner.plugins.outer.optimization.learned_selection import preference_vector
            preference_vector(options.get('objective_preferences'), [{'name': name} for name in definitions])
        if "model_entry" in options:
            raise ValueError("entry is selected by operation")
        hv = config["hypervolume"]
        values = [config["confidence"], config["minimum_cost_reduction"], config["maximum_failure_increase"],
                  config["minimum_ranking_gain"], options["exploration_fraction"], hv["absolute_tolerance"],
                  *hv["reference_point"].values(), *hv["scales"].values(), *config["objective_absolute_tolerance"].values()]
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError("finite")
        if hv["absolute_tolerance"] < 0 or any(value <= 0 for value in hv["scales"].values()) or any(value < 0 for value in config["objective_absolute_tolerance"].values()):
            raise ValueError("tolerances")
        if definitions is not None and (not definitions or HV_NAME in definitions or
                any(set(mapping) != set(definitions) for mapping in (hv["scales"], hv["reference_point"], config["objective_absolute_tolerance"]))):
            raise ValueError("objective keys")
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "Задайте бюджеты, test/OOD quotas, переменные по families, фиксированные HV масштабы/reference и допуски") from error


def run_method(planner, entry, bundle, intent, variables, configuration, directory, method):
    """Полный public L2–L4; отдельный cache для каждого метода, без обмена оценками."""
    from mission_planner.app.manipulator import MissionPlanner
    directory.mkdir(parents=True, exist_ok=True)
    saved_result = directory / "method-result.json"
    if saved_result.exists():
        return json.loads(saved_result.read_text())
    # После прерванного запуска wall time его последнего сегмента неизвестен.
    # Resume сохраняет science cache, но не выдаёт неполный timing за ускорение.
    timing = directory / "timing-started.json"
    cost_complete = not timing.exists()
    atomic_json(timing, {"started": True, "cost_complete": cost_complete})
    child = MissionPlanner(planner.project, registry=planner.registry, artifact_store=planner.artifact_store,
                           run_directory=directory, control=planner.control, progress=planner.progress,
                           payload_threshold_bytes=planner.payload_threshold_bytes)
    try:
        counted = CountingTwin(child.registry.resolve("twin", intent.scenario))
        child.registry.engines[("twin", counted.spec.plugin_id)] = counted
        # Baseline использует тот же измеряемый twin; фабрику выбирает адаптер прибора.
        scheduler = runtime_scheduler(child, intent.scenario, twin=counted)
        native_calls(child, intent.scenario, counted)
        child.registry.engines[("scheduler", scheduler.spec.plugin_id)] = scheduler
        candidate = intent.clone()
        candidate.scenario.profile.scheduler = scheduler.spec.plugin_id
        candidate.scenario.profile.outer = "learned" if method == "learned" else "nsga"
        candidate.scenario.config["learned_outer"] = dict(configuration["learned_outer"], model_entry=entry.name)
        arguments = {key: configuration[key] for key in ("generations", "population")}
        arguments.update(mode="pareto", control=planner.control, progress=planner.progress)
        started = time.monotonic()
        with measure_gds("current_L1_benchmark_method_segment") as counters:
            if method == "learned":
                result = LearnedOuterOptimizer(child).optimize(candidate, variables, child.evaluate, directory,
                                                              bundle=bundle, benchmark=True, **arguments)
            else:
                result = child.registry.get("outer", "nsga").optimize(candidate, variables, child.evaluate, directory, **arguments)
        elapsed = time.monotonic() - started
        # Полные PlanEvaluation читаются по одной из файлов cache; не собираем их
        # в большой список или второй объект проекта ради отчёта benchmark.
        outcomes, measured = defaultdict(int), ExecutionAccumulator()

        def summaries():
            for path in sorted((directory / "evaluations").glob("*.json")):
                payload = json.loads(path.read_text())
                if digest(payload["evaluation"]) != payload["sha256"]:
                    raise PlannerError("CACHE_CORRUPTED", "Повреждена оценка benchmark L1")
                value = payload["evaluation"]
                physical = value.get("twin", {}).get("success") if value.get("twin") else None
                structural = value["schedule"]["status"] == "FEASIBLE"
                outcomes["evaluated"] += 1
                outcomes["structurally_feasible"] += int(structural)
                outcomes["physical_success"] += int(physical is True)
                outcomes["false_feasible"] += int(value["feasible"] and (not structural or physical is not True))
                # Только один L3 payload; большие L4 arrays/covariance не загружаются.
                plan = ScheduleCandidate.from_dict(value["schedule"])
                twin = planner.materialize(TwinRunResult.from_dict(value["twin"])) if value.get("twin") else None
                summary = execution_summary(plan, twin, requested_goal_ids=[goal.name for goal in intent.goals.get_items()
                                                                           if not goal.parameters.get("generated_transition")])
                measured.add(summary)
                yield {"evaluation_file": path.name, "feasible": value["feasible"], "objectives": value["objectives"],
                       "science_metrics": (value.get("science") or {}).get("metrics"),
                       "execution_summary": summary, "gds": plan.diagnostics.get("gds_counters")}

        summaries_ref, _ = publish_records(planner, "outer-benchmark-executions", summaries())
        output = {"front": result["front"], "wall_s": elapsed, "cost_complete": cost_complete, "gds": counters.result(),
                  "full_native_calls": native_calls(child, intent.scenario, counted), 'twin_calls': counted.calls,
                  'baseline_engine': scheduler.spec.to_dict(),
                  "fallback": result.get("learned_fallback"), **outcomes,
                  "evaluation_count": result["evaluation_count"], "screened_candidates": result["screened_candidates"],
                  "screening_rounds": result.get("screening_rounds", 0),
                  "measured_execution": measured.result(), "execution_summaries_ref": summaries_ref.to_dict(),
                  "optimizer_result_ref": publish_json(planner, "outer-benchmark-search", result).to_dict()}
        atomic_json(saved_result, output)
        return output
    finally:
        child.close()


def benchmark_outer(planner, entry, dataset, configuration):
    """Два метода/одни instances/seeds; completed пары сохраняются и продолжаются."""
    from mission_planner.plugins.training.graph_transformer.evaluation.production_comparison import (
        prepare_previous,
        regression_metrics,
        run_previous,
    )
    from mission_planner.plugins.training.graph_transformer.inference.engine import ModelBundle
    require_storage(planner)
    config = deepcopy(configuration)
    config["role"] = "l1"
    config["diagnostics"] = diagnostic_configuration(config)
    validate_configuration(config)
    previous = prepare_previous(planner, entry, dataset, config)
    if entry.state in ("REJECTED", "RETIRED"):
        raise PlannerError("MODEL_ENTRY_REQUIRED", "Выберите активную model registry entry")
    if dataset.manifest["dataset_id"] != entry.contract["training_dataset_id"]:
        raise PlannerError("BENCHMARK_DATASET_MISMATCH", "Нужен закреплённый training dataset с test/OOD splits")
    if "simulator_value_training" not in entry.contract["trained_stages"]:
        raise PlannerError("MODEL_HEAD_UNTRAINED", "L1 benchmark требует measured value training")
    variables = [variable for items in config["variables_by_family"].values() for variable in items]
    if not variables or any(item.get("kind") not in ("preferred_start", "duration") for item in variables):
        raise PlannerError("BENCHMARK_CONFIG_INVALID", "L1 value head поддерживает preferred_start/duration")
    config["search_contract"] = outer_search_contract(config["learned_outer"], variables, config)
    versions = software_manifest(planner=planner)
    identity = digest({"model": entry.contract["weights_sha256"], "dataset": dataset.manifest["dataset_id"], "config": config, "versions": versions})
    directory = planner.run_directory / ("outer-benchmark-" + identity[:24])
    directory.mkdir(exist_ok=True)
    started = time.monotonic()
    bundle = ModelBundle(planner, entry)
    loading = time.monotonic() - started
    records, definitions, counts = [], {}, defaultdict(int)
    for row in iter_records(planner, by_role(dataset, "instances-index")):
        split = row["split"]
        if split not in config["split_limits"] or counts[split] >= config["split_limits"][split]:
            continue
        instance = read_json(planner, row["reference"])
        from mission_planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
        intent = restore_intent(instance)
        current = {item["name"]: {key: item.get(key) for key in ("source", "metric", "direction", "unit", "reduction", "bound")}
                   for item in intent.scenario.config.get("objectives", [])}
        validate_configuration(config, current)
        if definitions and definitions != current:
            raise PlannerError("BENCHMARK_OBJECTIVES_MISMATCH", "Единицы и определения objectives должны совпадать между families")
        definitions = current
        if row["family_id"] not in config["variables_by_family"]:
            raise PlannerError("BENCHMARK_CONFIG_INVALID", "Не заданы переменные для test/OOD family", family=row["family_id"])
        variables = config["variables_by_family"][row["family_id"]]
        record = {key: row[key] for key in ("instance_id", "family_id", "split")}
        record.update(seed=intent.seed, instance_ref=row["reference"], n_goals=len(intent.goals.get_items()),
                      n_nodes=len(instance["graph"]["node_features"]) if "graph" in instance else None)
        order = ["classical", "learned"] if intent.seed % 2 else ["learned", "classical"]
        record["execution_order"] = order
        for method in order:
            control_progress(planner, stage="outer_benchmark", completed=len(records), method=method)
            record[method] = run_method(planner, entry, bundle, intent, variables, config,
                                        safe_path(directory, row["instance_id"] + "/" + method), method)
        records.append(record)
        counts[split] += 1
        atomic_json(safe_path(directory, row["instance_id"] + ".json"), record)
        if all(counts[key] >= count for key, count in config["split_limits"].items()):
            break
    ranking = ranking_benchmark(planner, bundle, dataset, config)
    diagnostics = evaluate_model_diagnostics(planner, bundle, dataset, config, directory=directory)
    del bundle
    comparison = run_previous(planner, previous, dataset, records, config, directory)
    metrics = outer_metrics(records, ranking, definitions, config)
    metrics["model_diagnostics"] = diagnostics
    metrics["previous_production"] = regression_metrics(records, ranking, definitions, config, comparison)
    if previous is not None:
        metrics["gates"]["previous_production_noninferiority"] = metrics["previous_production"]["passed"]
    metrics["gates"]["measured_model_diagnostics"] = metrics["model_diagnostics"]["measured_test_family_coverage"]
    metrics["gates"]["complete_gds_diagnostics"] = bool(records) and all(
        row[method].get("cost_complete", False) and row[method].get("gds", {}).get("native_counts_complete", False)
        for row in records for method in (("classical", "learned", "previous") if previous else ("classical", "learned")))
    metrics["passed"] = all(metrics["gates"].values())
    metrics["cold_model_loading_s"] = loading
    evidence = {"records": records, "metrics": metrics, "versions": versions, "configuration": config,
                "objective_definitions": definitions,
                "model_hash": entry.contract["weights_sha256"], "dataset_hash": dataset.manifest["dataset_id"]}
    reference = publish_json(planner, "outer-benchmark-results", evidence)
    from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
        publish_summary,
    )
    summary_ref = publish_summary(planner, evidence, reference)
    return BenchmarkRun(name="outer-benchmark-" + identity[:24], model_hash=evidence["model_hash"], dataset_hash=evidence["dataset_hash"],
                        configuration=config, metrics=metrics, records=records, artifacts=[reference, summary_ref],
                        provenance={"versions": versions, "results_ref": reference.to_dict(), "objective_definitions": definitions})
