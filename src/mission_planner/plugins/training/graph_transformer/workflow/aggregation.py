"""Dataset aggregation L1/L2: on-policy proposals, disagreement и ensemble variance.

Новые trajectory берутся только из train families. Замороженные validation/test
сохраняются без изменения. Expensive labels создаёт обычная L3/L4 MSB стадия.
"""

import math
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from mission_planner.domain import DatasetManifest, ScheduleCandidate, TeacherPlans
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
    require_storage,
)
from mission_planner.plugins.training.graph_transformer.data.production import control_progress
from mission_planner.plugins.training.graph_transformer.environment.teachers import (
    check_plan,
    prepare_teacher,
    run_teacher,
)
from mission_planner.storage.local_project_store import digest


def validate_aggregation_inputs(planner, base, instances):
    """Исключить повтор held-out задач до model collection и дорогой симуляции."""
    from mission_planner.plugins.training.graph_transformer.data.partitions import partition_index
    with partition_index(planner) as partitions:
        for row in iter_records(planner, by_role(base, "instances-index")):
            partitions.add(row, read_json(planner, row["reference"]))
        for row in iter_records(planner, by_role(instances, "instances-index")):
            if row["split"] != "train" or base.manifest["family_splits"].get(row["family_id"], "train") != "train":
                raise PlannerError("TRAINING_SPLIT_LEAKAGE", "Новые trajectories пересекают held-out family")
            partitions.add(row, read_json(planner, row["reference"]))


def collect_model_plans(planner, instances, entries, configuration):
    """Подключаемый teacher и neural proposals; uncertainty — вектор в единицах²."""
    from mission_planner.plugins.training.graph_transformer.inference.engine import (
        ModelBundle,
        decode_proposals,
        value_prediction,
    )
    require_storage(planner)
    if not 1 <= len(entries) <= 16 or len({entry.contract["weights_sha256"] for entry in entries}) != len(entries):
        raise PlannerError("AGGREGATION_CONFIG_INVALID", "Нужны разные model checkpoints; ensemble от 1 до 16")
    supervised = ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking']
    if any(entry.contract['trained_stages'] != supervised or entry.state in ('RETIRED', 'REJECTED') for entry in entries):
        raise PlannerError('TRAINING_STAGE_ORDER', 'До dataset aggregation нужны последовательно завершённые imitation, value и ranking')
    from mission_planner.plugins.training.graph_transformer.workflow.active_learning import (
        selection_configuration,
    )
    config, variance_sources, variance_excluded = selection_configuration(configuration, entries)
    from mission_planner.app.provenance import software_manifest
    from mission_planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
    gate = VersionGate(instances.configuration.get('version_policy'), software_manifest(planner=planner))
    priorities = config["selection_priority"]
    thresholds = config.get("variance_thresholds", {})
    boundary = config.get("window_boundary_s")
    bundles = []
    descriptor = tempfile.NamedTemporaryFile(prefix="active-selection-", suffix=".sqlite", dir=planner.run_directory, delete=False)
    path = Path(descriptor.name); descriptor.close()
    database = sqlite3.connect(path)
    database.execute("CREATE TABLE candidates (plan TEXT PRIMARY KEY, family TEXT, priority INTEGER, tie TEXT)")
    count = 0

    def signature(plan):
        """Сравнить решения, включая предметные parameters; ID записи/паспорт не являются решением."""
        fields = ('goal_id', 'kind', 'target_id', 'start_s', 'duration_s', 'resources', 'parameters', 'locked', 'block_id')
        return sorted(({key: getattr(action, key) for key in fields} for action in plan.actions), key=digest)

    def records():
        nonlocal count
        for row in iter_records(planner, by_role(instances, "instances-index")):
            if row["split"] != "train":
                raise PlannerError("AGGREGATION_HOLDOUT_FORBIDDEN", "Новые on-policy trajectories разрешены только в train")
            if count >= config["max_instances"]:
                raise PlannerError("AGGREGATION_BUDGET", "Instances превышают согласованный aggregation budget")
            from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
                read_instance,
                restore_intent,
            )
            instance = read_instance(planner, row['reference'])
            intent = restore_intent(instance)
            gate.adapter(intent.scenario.scenario, training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins()))
            graph = instance["graph"]
            front, history = evidence.instance(intent, row['family_id'])
            ood = [bundle.ood(graph, range_tolerance=config["search"].get("ood_range_tolerance", 0.)) for bundle in bundles]
            prepared, teacher_metadata = prepare_teacher(planner, intent, seed=intent.seed, physical_checks=False)
            gate.engine(prepared.engine)
            teacher = run_teacher(prepared)
            candidates = [(teacher, teacher_metadata['generator_id'], None)]
            teacher_key = digest(signature(teacher))
            proposed_by = {teacher_key: set()}
            eligible_models = []
            from mission_planner.domain.block_decisions import prepare_block_candidate
            proposal_intent, rejected = prepare_block_candidate(intent)
            for index, bundle in enumerate(bundles):
                if ood[index]["detected"] or rejected is not None:
                    continue
                model_hash = bundle.contract["weights_sha256"]
                eligible_models.append(model_hash)
                proposals, _ = decode_proposals(planner, bundle, proposal_intent, graph, config["search"])
                for proposal in proposals[:config["max_proposals_per_model"]]:
                    plan = check_plan(planner, ScheduleCandidate(name="on-policy", scenario=proposal_intent.scenario.clone(),
                                          blocks=[block.clone() for block in proposal_intent.blocks],
                                          goals=proposal_intent.goals.clone(), actions=proposal["actions"]))
                    key = digest(signature(plan))
                    if key not in proposed_by:
                        candidates.append((plan, 'NEURAL_POLICY', model_hash))
                        proposed_by[key] = set()
                    proposed_by[key].add(model_hash)
            for plan, generator, model_hash in candidates:
                predictions = [value_prediction(bundle, intent, plan, graph, plugins=planner.registry.application_plugins()) if not status["detected"] else None
                               for bundle, status in zip(bundles, ood)]
                variance = None
                if len(bundles) >= 2 and variance_sources and all(prediction is not None for prediction in predictions):
                    with np.errstate(over='ignore', invalid='ignore'):
                        variance = {head: float(np.var([prediction["metrics"][head] for prediction in predictions], ddof=1)) for head in variance_sources}
                    if any(not math.isfinite(value) for value in variance.values()):
                        raise PlannerError('MODEL_PREDICTION_INVALID', 'Переполнение межмодельной дисперсии')
                margins = []
                for action in plan.actions:
                    goal = plan.goals.get(action.goal_id)
                    windows = [(window.start_s, window.end_s) for window in goal.windows] or [(0., intent.scenario.horizon_s)]
                    margins.append(max(min(action.start_s - lower, upper - action.get_end_s()) for lower, upper in windows))
                margin = min(margins) if margins else None
                key = digest(signature(plan))
                proposal_models = sorted(proposed_by[key])
                disagreement_available = len(eligible_models) >= 2
                flags = {"ood": any(value["detected"] for value in ood), "disagreement": key != teacher_key,
                         'model_disagreement': disagreement_available and 0 < len(proposal_models) < len(eligible_models),
                         "high_uncertainty": variance is not None and any(variance[head] > threshold for head, threshold in thresholds.items()),
                         "window_boundary": margin is not None and boundary is not None and margin <= boundary}
                criteria = {}
                if config.get('physical_boundary'):
                    from mission_planner.plugins.training.graph_transformer.workflow.active_criteria import (
                        boundary_result,
                    )
                    criteria['physical_boundary'] = boundary_result(predictions, config['physical_boundary'], variance_sources)
                if front is not None:
                    criteria['pareto_improvement'] = front.evaluate(predictions)
                if config.get('prediction_error'):
                    criteria['prediction_error'] = history
                flags.update({name: result['selected'] for name, result in criteria.items()})
                identifier = digest({"instance": row["instance_id"], "actions": [action.to_dict() for action in plan.actions],
                                     "generator": generator, "model": model_hash, "configuration": config,
                                     'ensemble': [entry.contract['weights_sha256'] for entry in entries],
                                     'instance_sha256': row['reference']['sha256'], 'teacher': teacher_metadata,
                                     'selection_evidence': evidence.provenance()['identity']})
                record = {"plan_id": identifier, "instance_id": row["instance_id"], "instance_ref": row["reference"],
                          "family_id": row["family_id"], "split": "train", "seed": intent.seed, "generator_id": generator,
                          'generator': {'engine_id': generator, 'model_hash': model_hash} if model_hash else teacher_metadata['engine'],
                          'generator_version': 'sha256:' + model_hash if model_hash else teacher_metadata['engine']['plugin_version'],
                          'generator_parameters': config if model_hash else teacher_metadata['parameters'],
                          'teacher_provenance': teacher_metadata, 'status': plan.status,
                          'actions': [a.to_dict() for a in plan.actions],
                          'extra_goals': [g.to_dict() for g in plan.goals.get_items() if g.name not in graph['goal_ids']],
                          'violations': [v.to_dict() for v in plan.violations],
                          "diagnostics": plan.to_dict()["diagnostics"], "label_scope": "structural_only", "planning_wall_s": None,
                          "active_learning": {"flags": flags, "ensemble_predictions": predictions, "ensemble_variance": variance,
                                              'variance_sources': variance_sources, 'variance_excluded': variance_excluded,
                                              'prediction_sources': variance_sources, 'criteria': criteria,
                                              'evidence': evidence.provenance(),
                                              'proposal_models': proposal_models, 'eligible_models': eligible_models,
                                              'model_disagreement_available': disagreement_available,
                                              "window_margin_s": margin, "models": [entry.contract["weights_sha256"] for entry in entries]}}
                reference = publish_json(planner, "on-policy-plan", record)
                priority = sum(int(flags[name]) * 2**(len(priorities)-index-1) for index, name in enumerate(priorities))
                if priority and plan.status == "FEASIBLE":
                    database.execute("INSERT INTO candidates VALUES (?,?,?,?)", (identifier, row["family_id"], priority, digest({"id": identifier, "seed": config["seed"]})))
                yield {"plan_id": identifier, "instance_id": row["instance_id"], "family_id": row["family_id"], "split": "train", "reference": reference.to_dict()}
            count += 1
            control_progress(planner, stage="collect_model_plans", completed=count, total=config["max_instances"])

    try:
        from mission_planner.plugins.training.graph_transformer.workflow.active_evidence import ActiveEvidence
        evidence = ActiveEvidence(planner, database, config, variance_sources)
        bundles = [ModelBundle(planner, entry) for entry in entries]
        original, total = publish_records(planner, "plans-index", records())
        database.commit()
        # Round-robin по семьям; внутри семьи — явная lexicographic priority.
        # Это allocation policy бюджета, не физическая метрика/ground truth.
        database.execute('CREATE TABLE selected (plan TEXT PRIMARY KEY)')
        database.execute("""INSERT INTO selected SELECT plan FROM (
            SELECT plan,family,ROW_NUMBER() OVER (PARTITION BY family ORDER BY priority DESC,tie) AS position FROM candidates)
            ORDER BY position,family LIMIT ?""", (min(config["max_rollouts"], total),))
        selected_count = database.execute('SELECT COUNT(*) FROM selected').fetchone()[0]
        reference, _ = publish_records(planner, "plans-index", ({**row, "simulate": database.execute(
            'SELECT 1 FROM selected WHERE plan=?', (row['plan_id'],)).fetchone() is not None}
                                       for row in iter_records(planner, original)))
        return TeacherPlans(name="on-policy-plans", instances_ref=by_role(instances, "instances-index"), artifacts=[reference],
                            configuration={"dataset_aggregation": config, "models": [entry.contract["weights_sha256"] for entry in entries],
                                           'version_policy': gate.policy},
                            provenance={"plan_count": total, "selected_rollouts": selected_count, "instances": count,
                                        'selection_evidence': evidence.provenance()})
    finally:
        database.close(); path.unlink(missing_ok=True)


def merge_statistics(first, second):
    """Точное объединение population moments, без подмены constant variance на scale=1."""
    n, m = first["count"], second["count"]
    a, b = np.asarray(first["mean"]), np.asarray(second["mean"])
    va = np.where(np.asarray(first["minimum"]) == first["maximum"], 0., np.asarray(first["scale"])**2)
    vb = np.where(np.asarray(second["minimum"]) == second["maximum"], 0., np.asarray(second["scale"])**2)
    mean = (n*a + m*b)/(n+m)
    variance = (n*va + m*vb + (a-b)**2*n*m/(n+m))/(n+m)
    return {"count": n+m, "mean": mean.tolist(), "scale": np.where(variance > 0, np.sqrt(variance), 1.).tolist(),
            "minimum": np.minimum(first["minimum"], second["minimum"]).tolist(),
            "maximum": np.maximum(first["maximum"], second["maximum"]).tolist()}


def merge_datasets(planner, base, delta):
    """Append-only dataset revision; сохранённые holdout episodes не пересчитываются."""
    from mission_planner.plugins.training.graph_transformer.data.manifests import (
        finalize_manifest,
        merge_source_metadata,
        validate_dataset_artifacts,
    )
    validate_dataset_artifacts(base)
    validate_dataset_artifacts(delta)
    if set(delta.manifest["splits"]) != {"train"}:
        raise PlannerError("AGGREGATION_HOLDOUT_FORBIDDEN", "DeltaDataset должен содержать только train")
    for family in delta.manifest["family_splits"]:
        if base.manifest["family_splits"].get(family, "train") != "train":
            raise PlannerError("TRAINING_SPLIT_LEAKAGE", "Held-out family нельзя включить в aggregation train")
    if any(base.manifest[key] != delta.manifest[key] for key in ("feature_schema", "action_schema")):
        raise PlannerError("DATASET_SCHEMA_MISMATCH", "Нельзя объединить несовместимые схемы")
    definitions = dict(base.manifest["objective_definitions"])
    for name, definition in delta.manifest["objective_definitions"].items():
        if name in definitions and definitions[name] != definition:
            raise PlannerError("DATASET_OBJECTIVE_CONFLICT", "Единицы/определение objective изменены в delta")
        definitions[name] = definition
    def instances():
        from mission_planner.plugins.training.graph_transformer.data.partitions import partition_index
        with partition_index(planner) as partitions:
            for dataset in (base, delta):
                for row in iter_records(planner, by_role(dataset, "instances-index")):
                    partitions.add(row, read_json(planner, row["reference"]))
                    yield row

    instances_ref, instance_count = publish_records(planner, "instances-index", instances())
    references = [instances_ref]
    counts = {}
    for role in ("episodes-index", "prefix-index", "ranking-index"):
        def records():
            for dataset in (base, delta):
                yield from iter_records(planner, by_role(dataset, role))
        reference, count = publish_records(planner, role, records())
        references.append(reference); counts[role] = count
    first, second = base.manifest, delta.manifest
    manifest = {**first, "instance_count": instance_count, "episode_count": counts["episodes-index"],
                "prefix_count": counts["prefix-index"], "ranking_pair_count": counts["ranking-index"],
                "parent_datasets": [first["dataset_id"], second["dataset_id"]],
                "family_splits": first["family_splits"] | second["family_splits"],
                "objective_definitions": definitions,
                "normalization": {key: merge_statistics(first["normalization"][key], second["normalization"][key]) for key in first["normalization"]},
                "hashes": {ref.role: ref.sha256 for ref in references},
                "sampling_policy": {"mode": "dataset_aggregation", "base": first["sampling_policy"], "delta": second["sampling_policy"]},
                "provenance": {"base": first["provenance"], "delta": second["provenance"]}}
    for key in ("splits", "sources", "measured_by_split"):
        manifest[key] = dict(Counter(first[key]) + Counter(second[key]))
    for key in ("supported_scenarios", "type_vocabulary", "constraint_types", "random_seeds"):
        manifest[key] = sorted(set(first[key]) | set(second[key]))
    for key in ("expensive_label_count", "expensive_rollout_count", "full_native_calls"):
        manifest[key] = first[key] + second[key]
    targets = dict(first["target_normalization"])
    for name, value in second["target_normalization"].items():
        targets[name] = merge_statistics(targets[name], value) if name in targets else value
    manifest["target_normalization"] = targets
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import merge_sources
    manifest['head_label_sources'] = merge_sources(first['head_label_sources'], second['head_label_sources'])
    manifest.update(merge_source_metadata(first, second))
    manifest = finalize_manifest(planner, manifest)
    references.append(publish_json(planner, "dataset-manifest", manifest))
    return DatasetManifest(name="aggregated-" + manifest["dataset_id"][:20], manifest=manifest, artifacts=references)
