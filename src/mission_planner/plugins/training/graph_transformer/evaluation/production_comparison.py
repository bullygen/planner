"""§38: регрессия относительно прежних PRODUCTION весов той же роли L1/L2.

Использует те же immutable holdouts и измеренные L3/L4 исходы. Предыдущая
модель загружается после освобождения кандидата; одновременно два encoder
не нужны. Отсутствие предыдущей модели явно записывается в evidence.
"""

import json
import time
from copy import deepcopy

from mission_planner.domain import DatasetManifest, ModelRegistryEntry
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
from mission_planner.storage.local_project_store import atomic_json, safe_path


def prepare_previous(planner, entry, dataset, configuration):
    """Закрепить одну запись и approved settings до формирования benchmark identity."""
    role = configuration.get("role", "l2")
    retired = {item.provenance.get("parent_entry") for item in planner.project.get_items()
               if isinstance(item, ModelRegistryEntry) and item.state == "RETIRED"}
    choices = [item for item in planner.project.get_items() if isinstance(item, ModelRegistryEntry)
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
    from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import (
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
    datasets = [item for item in planner.project.get_items() if isinstance(item, DatasetManifest)
                and item.manifest.get("dataset_id") == previous.contract["training_dataset_id"]]
    if not datasets:
        raise PlannerError("PREVIOUS_DATASET_REQUIRED", "Нужен dataset предыдущей модели для проверки holdouts")
    prior = datasets[0]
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
    from mission_planner.plugins.training.graph_transformer.data.production import control_progress
    from mission_planner.plugins.training.graph_transformer.environment.runtime import (
        native_calls,
        runtime_scheduler,
    )
    from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import (
        CountingTwin,
        evaluate_plan,
    )
    from mission_planner.plugins.training.graph_transformer.inference.engine import (
        ModelBundle,
        infer_schedule,
    )
    verify_holdouts(planner, previous, dataset, records)
    started = time.monotonic()
    bundle = ModelBundle(planner, previous)
    loading = time.monotonic() - started
    approved = configuration["previous_production"]["approved_configuration"]
    for index, record in enumerate(records):
        control_progress(planner, stage="previous_production_benchmark", completed=index, total=len(records))
        from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
            read_instance,
            restore_intent,
        )
        intent = restore_intent(read_instance(planner, record["instance_ref"]))
        path = safe_path(directory, record["instance_id"] + "/previous")
        path.mkdir(parents=True, exist_ok=True)
        if configuration.get("role") == "l1":
            from mission_planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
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
            counting = CountingTwin(planner.registry.resolve("twin", intent.scenario))
            scheduler = runtime_scheduler(planner, intent.scenario, twin=counting)
            native_calls(planner, intent.scenario, counting)
            started = time.monotonic()
            with measure_gds("previous_production_L2_benchmark_method") as counters:
                try:
                    plan = infer_schedule(planner, previous, intent, approved["inference"], bundle=bundle, scheduler=scheduler, benchmark=True)
                    outcome = evaluate_plan(planner, plan, intent.seed, counting,
                        requested_goal_ids=[goal.name for goal in intent.goals.get_items()
                                            if not goal.parameters.get("generated_transition")])
                    outcome["search"] = plan.diagnostics.get("learned")
                except Exception as error:
                    raise PlannerError("PREVIOUS_MODEL_EVALUATION_FAILED", "Не удалось оценить предыдущую модель; регрессия не подтверждена", error=str(error)) from error
            outcome["gds"] = counters.result()
            outcome.update(wall_s=time.monotonic() - started,
                           full_native_calls=native_calls(planner, intent.scenario, counting),
                           twin_calls=counting.calls, baseline_engine=scheduler.spec.to_dict())
            atomic_json(checkpoint, outcome)
            record["previous"] = outcome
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
        from mission_planner.plugins.training.graph_transformer.evaluation.outer_benchmark import (
            outer_metrics,
        )
        metrics = outer_metrics(rows, ranking, definitions, configuration)
    else:
        from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import benchmark_metrics
        metrics = benchmark_metrics(rows, ranking, definitions, configuration)
    required = {"enough_test_families", "no_observed_hidden_physical_failure", "failure_noninferiority"}
    if l1:
        required |= {"all_classical_fronts_covered", "all_retained_plans_physically_checked"}
    gates = {key: value for key, value in metrics["gates"].items() if key in required or key.startswith("objective:")}
    return {**report, "gates": gates, "passed": all(gates.values()), "intervals": metrics["intervals"],
            "algorithms": metrics["algorithms"], "by_problem_size": metrics["by_problem_size"],
            "baseline_label_in_metrics": "gds", "baseline_meaning": "previous_production_model"}
