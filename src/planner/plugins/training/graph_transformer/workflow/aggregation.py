"""Dataset aggregation L1/L2: on-policy proposals, disagreement и ensemble variance.

Новые trajectory берутся только из train families. Замороженные validation/test
сохраняются без изменения. Expensive labels создаёт обычная L3/L4 MSB стадия.
"""

import json
import math
from collections import Counter

import numpy as np

from planner.domain import DatasetManifest, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.training.core import control_progress
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_plans,
    publish_records,
    read_json,
    require_storage,
    temporary_database,
)
from planner.plugins.training.graph_transformer.data.batches.production import save_plan
from planner.plugins.training.graph_transformer.environment.registry import check_plan
from planner.plugins.training.graph_transformer.environment.teachers import (
    prepare_teacher,
    run_teacher,
)
from planner.plugins.training.graph_transformer.model.contracts import STAGES
from planner.storage.local_project_store import digest


def validate_aggregation_inputs(planner, base, instances):
    """Исключить повтор held-out задач до model collection и дорогой симуляции."""
    from planner.plugins.training.graph_transformer.data.partitions import partition_index
    with partition_index(planner) as partitions:
        for row in iter_records(planner, by_role(base, "instances-index")):
            partitions.add(row, read_json(planner, row["reference"]))
        for row in iter_records(planner, by_role(instances, "instances-index")):
            if row["split"] != "train" or base.manifest["family_splits"].get(row["family_id"], "train") != "train":
                raise PlannerError("TRAINING_SPLIT_LEAKAGE", "Новые trajectories пересекают held-out family")
            partitions.add(row, read_json(planner, row["reference"]))


def collect_model_plans(planner, instances, entries, configuration):
    """Подключаемый teacher и neural proposals; uncertainty — вектор в единицах²."""
    from planner.plugins.training.graph_transformer.inference.engine import (
        ModelBundle,
        decode_proposals,
        value_prediction,
    )
    require_storage(planner)
    ensemble = [entry.contract["weights_sha256"] for entry in entries] if 1 <= len(entries) <= 16 else []
    if not ensemble or len(set(ensemble)) != len(entries):
        raise PlannerError("AGGREGATION_CONFIG_INVALID", "Нужны разные model checkpoints; ensemble от 1 до 16")
    supervised = list(STAGES)
    if any(entry.contract['trained_stages'] != supervised or entry.state in ('RETIRED', 'REJECTED') for entry in entries):
        raise PlannerError('TRAINING_STAGE_ORDER', 'До dataset aggregation нужны последовательно завершённые imitation, value и ranking')
    from planner.plugins.training.graph_transformer.workflow.selection.learning import (
        selection_configuration,
    )
    config, variance_sources, variance_excluded = selection_configuration(configuration, entries)
    from planner.runtime.provenance import software_manifest
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    gate = VersionGate(instances.configuration.get('version_policy'), software_manifest(planner=planner))
    priorities = config["selection_priority"]
    thresholds = config.get("variance_thresholds", {})
    boundary = config.get("window_boundary_s")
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
            from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
            instance = read_json(planner, row['reference'])
            intent = restore_intent(instance)
            gate.domain(planner, intent.scenario.scenario)
            graph = instance["graph"]
            front, history = evidence.instance(intent, row['family_id'])
            ood = [bundle.ood(graph, range_tolerance=config["search"].get("ood_range_tolerance", 0.)) for bundle in bundles]
            prepared, teacher_metadata = prepare_teacher(planner, intent, seed=intent.seed, physical_checks=False)
            gate.engine(prepared.engine)
            teacher = run_teacher(prepared)
            teacher_key = digest(signature(teacher))
            candidates = {teacher_key: (teacher, None, set())}
            eligible_models = []
            from planner.domain.block_decisions import prepare_block_candidate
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
                    if key not in candidates:
                        candidates[key] = (plan, model_hash, set())
                    candidates[key][2].add(model_hash)
            for key, (plan, model_hash, proposed_by) in candidates.items():
                generator = 'NEURAL_POLICY' if model_hash else teacher_metadata['generator_id']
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
                proposal_models = sorted(proposed_by)
                disagreement_available = len(eligible_models) >= 2
                flags = {"ood": any(value["detected"] for value in ood), "disagreement": key != teacher_key,
                         'model_disagreement': disagreement_available and 0 < len(proposal_models) < len(eligible_models),
                         "high_uncertainty": variance is not None and any(variance[head] > threshold for head, threshold in thresholds.items()),
                         "window_boundary": margin is not None and boundary is not None and margin <= boundary}
                criteria = {}
                if config.get('physical_boundary'):
                    from planner.plugins.training.graph_transformer.workflow.selection.criteria import (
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
                                     'ensemble': ensemble,
                                     'instance_sha256': row['reference']['sha256'], 'teacher': teacher_metadata,
                                     'selection_evidence': selection_evidence['identity']})
                active = {"flags": flags, "ensemble_predictions": predictions, "ensemble_variance": variance,
                          'variance_sources': variance_sources, 'variance_excluded': variance_excluded,
                          'prediction_sources': variance_sources, 'criteria': criteria,
                          'evidence': selection_evidence,
                          'proposal_models': proposal_models, 'eligible_models': eligible_models,
                          'model_disagreement_available': disagreement_available,
                          "window_margin_s": margin, "models": ensemble}
                model = {'generator_id': generator, 'generator': {'engine_id': generator, 'model_hash': model_hash},
                         'generator_version': 'sha256:' + model_hash, 'generator_parameters': config} if model_hash else {}
                record = save_plan(planner, 'on-policy-plan', row, identifier, plan, graph['goal_ids'], intent.seed,
                                   teacher_metadata, label_scope='structural_only', active_learning=active, **model)
                priority = sum(int(flags[name]) * 2**(len(priorities)-index-1) for index, name in enumerate(priorities))
                eligible = priority and plan.status == "FEASIBLE"
                tie = digest({"id": identifier, "seed": config["seed"]}) if eligible else None
                yield identifier if eligible else None, row["family_id"], priority, tie, json.dumps(record)
            count += 1
            control_progress(planner, stage="collect_model_plans", completed=count, total=config["max_instances"])

    with temporary_database(planner.run_directory, 'active-selection-') as database:
        from planner.plugins.training.graph_transformer.workflow.selection.evidence import ActiveEvidence
        evidence = ActiveEvidence(planner, database, config, variance_sources)
        selection_evidence = evidence.provenance()
        bundles = [ModelBundle(planner, entry) for entry in entries]
        # Все строки идут в итоговый индекс по порядку вставки. Только допустимые
        # кандидаты с ненулевым приоритетом участвуют в отборе по семьям.
        database.execute("""CREATE TABLE candidates (
            plan TEXT UNIQUE, family TEXT, priority INTEGER, tie TEXT, record TEXT, simulate INTEGER DEFAULT 0)""")
        total = database.executemany("INSERT INTO candidates VALUES (?,?,?,?,?,0)", records()).rowcount
        selected = database.execute("""UPDATE candidates SET simulate=1 WHERE plan IN (
            SELECT plan FROM (
                SELECT plan,family,ROW_NUMBER() OVER (PARTITION BY family ORDER BY priority DESC,tie) AS position
                FROM candidates WHERE plan IS NOT NULL)
            ORDER BY position,family LIMIT ?)""", (min(config["max_rollouts"], total),)).rowcount
        rows = database.execute("SELECT record,simulate FROM candidates ORDER BY rowid")
        return publish_plans(planner, 'on-policy-plans', ({**json.loads(row), 'simulate': bool(flag)} for row, flag in rows),
                             by_role(instances, 'instances-index'),
                             {'dataset_aggregation': config, 'models': ensemble, 'version_policy': gate.policy},
                             {'selected_rollouts': selected, 'instances': count, 'selection_evidence': selection_evidence})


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
    from planner.plugins.training.graph_transformer.data.manifests import (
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
        from planner.plugins.training.graph_transformer.data.partitions import partition_index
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
    from planner.plugins.training.graph_transformer.metrics.label_sources import merge_sources
    manifest['head_label_sources'] = merge_sources(first['head_label_sources'], second['head_label_sources'])
    manifest.update(merge_source_metadata(first, second))
    manifest = finalize_manifest(planner, manifest)
    references.append(publish_json(planner, "dataset-manifest", manifest))
    return DatasetManifest(name="aggregated-" + manifest["dataset_id"][:20], manifest=manifest, artifacts=references)
