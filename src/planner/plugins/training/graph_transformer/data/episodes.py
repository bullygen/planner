"""Общий L1/L2 dataset: целые episodes, компактный prefix index и Pareto pairs.

Физические labels приходят только от scenario-specific L3/L4. Здесь нет
суррогатной физики: неполученные метрики остаются null и не участвуют в loss.
"""

import base64
import json
import math
import sqlite3
import tempfile
from pathlib import Path

import numpy as np

from planner.domain import DatasetManifest
from planner.errors import PlannerError
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
    require_storage,
)
from planner.plugins.training.graph_transformer.data.production import control_progress, restore_plan
from planner.plugins.training.graph_transformer.environment.masks import hard_mask
from planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    RunningStatistics,
    prefix_state,
    require_graph_schema,
)


def pack_masks(rows):
    """Закодировать строки в T×(goals+EOS) бит без выделения полной булевой матрицы."""
    packed, pending, width, count = bytearray(), np.empty(0, dtype=bool), None, 0
    for row in rows:
        array = np.asarray(row, dtype=bool)
        if array.ndim != 1 or not array.size or (width is not None and array.size != width):
            raise PlannerError('TRAINING_MASK_INVALID', 'Нужны непустые строки масок одинаковой длины')
        width, count = array.size, count + 1
        joined = np.concatenate((pending, array)) if pending.size else array
        full_bytes = joined.size // 8
        packed.extend(np.packbits(joined[:full_bytes * 8], bitorder='little').tobytes())
        pending = joined[full_bytes * 8:].copy()
    if not count:
        raise PlannerError('TRAINING_MASK_INVALID', 'Нужна непустая двумерная матрица масок')
    if pending.size:
        packed.extend(np.packbits(pending, bitorder='little').tobytes())
    return {'shape': [count, width], 'bits': base64.b64encode(packed).decode('ascii')}


def unpack_masks(value):
    """Восстановить точные внешние маски; padding bits не являются действиями."""
    from planner.plugins.training.graph_transformer.data.episode_contract import mask_bytes
    return np.unpackbits(np.frombuffer(mask_bytes(value), dtype=np.uint8),
                         bitorder="little", count=math.prod(value["shape"])).reshape(value["shape"]).view(np.bool_)


def physical_components(value, path=""):
    """Развернуть полученный вектор ресурсов/state, сохраняя имена и индексы компонент."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from physical_components(item, path + "." + key if path else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from physical_components(item, path + f"[{index}]")
    elif isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        yield path, float(value)


def episode_record(planner, row):
    """Одна физическая траектория даёт T+1 states, а не T копий instance/telemetry."""
    plan_record = read_json(planner, row["reference"])
    instance, intent, plan = restore_plan(planner, plan_record)
    graph = instance["graph"]
    require_graph_schema(graph)
    positions = {goal: i for i, goal in enumerate(graph["goal_ids"])}
    actions = sorted([action for action in plan.actions if action.goal_id in positions], key=lambda a: (a.start_s, a.name))
    labels = read_json(planner, row["evaluation_ref"]) if row.get("evaluation_ref") else None
    from planner.domain.plans import schedule_hash
    if (any(plan_record[key] != row[key] for key in ('plan_id', 'instance_id', 'family_id', 'split'))
            or instance['instance_id'] != row['instance_id']
            or (labels is not None and (labels['provenance']['instance_hash'] != plan_record['instance_ref']['sha256']
                or labels['provenance']['plan_hash'] != schedule_hash(plan)
                or labels['provenance']['seed'] != plan_record['seed']))):
        raise PlannerError('TRAINING_EPISODE_SOURCE_MISMATCH', 'План или labels относятся к другому входу/плану/seed')
    provenance = {"label_scope": plan_record["label_scope"]}
    if provenance["label_scope"] == "physical":
        provenance["physical_teacher_status"] = plan_record.get("status", "UNKNOWN")
    policy_feasible = plan.status == "FEASIBLE" and provenance.get("physical_teacher_status", "FEASIBLE") == "FEASIBLE"
    eligible, states = [], []
    targets = [positions[action.goal_id] for action in actions] + [len(positions)]
    def mask_rows():
        """Каждая внешняя маска упаковывается до расчёта следующего prefix."""
        for step, target in enumerate(targets):
            result = hard_mask(intent, actions[:step], plugins=planner.registry.application_plugins())
            eligible.append(bool(policy_feasible and result["mask"][target]))
            states.append(prefix_state(intent, actions[:step], plugins=planner.registry.application_plugins()))
            yield result['mask']
    masks = pack_masks(mask_rows())
    if labels and labels['state_features']:
        if (len(labels['state_features']) != len(states)
                or labels.get('state_goal_ids') != [action.goal_id for action in actions]):
            raise PlannerError('TRAINING_EPISODE_SOURCE_MISMATCH', 'Состояния L3 относятся к другой последовательности действий')
        states = labels["state_features"]
    metrics = {"duration_s": max((a.get_end_s() for a in plan.actions), default=0.)}
    for name, value in (labels.get("objectives") or {}).items() if labels else ():
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            metrics["objective:" + name] = float(value)
    if labels and labels['simulation_success'] is not None:
        from planner.plugins.training.graph_transformer.metrics.physical_labels import selected_values
        for name, value in selected_values(labels):
            metrics["resource:" + name] = value
    episode = {"schema_version": "planner-training-episode-1.0", "episode_id": row["plan_id"],
               "instance_id": row["instance_id"], "instance_ref": plan_record["instance_ref"],
               "plan_ref": row["reference"], "evaluation_ref": row.get("evaluation_ref"),
               "family_id": row["family_id"], "split": row["split"],
               "generator": {"engine_id": plan_record["generator_id"], "engine": plan_record["generator"], "seed": plan_record["seed"]},
               "teacher_actions": targets, "policy_eligible": eligible, "action_goal_ids": graph['goal_ids'],
               "valid_action_masks": masks, "state_trace_summary": states,
               "structural_feasible": plan.status == "FEASIBLE",
               "simulation_success": labels["simulation_success"] if labels else None,
               "simulation_summary": {"status": labels["status"], "full_native_calls": labels["full_native_calls"]} if labels else None,
               "metrics": metrics, "objective_directions": {"objective:" + item["name"]: item["direction"]
                                                             for item in intent.scenario.config.get("objectives", [])},
               "objective_definitions": {"objective:" + item["name"]: {key: item.get(key) for key in ("source", "metric", "direction", "unit", "reduction", "bound")}
                                         for item in intent.scenario.config.get("objectives", [])},
               "violations": [v.to_dict() for v in plan.violations], "provenance": provenance}
    from planner.plugins.training.graph_transformer.data.episode_contract import (
        canonical_fields,
        validate_episode,
    )
    return validate_episode(canonical_fields(episode, plan_record, labels), graph=graph)


def build_dataset(planner, teachers, *, max_pairs_per_instance=64):
    """Все индексы streaming; SQLite сортирует пары без загрузки полного набора в RAM."""
    require_storage(planner)
    if not 0 <= max_pairs_per_instance <= 10000:
        raise PlannerError("TRAINING_BUDGET", "Предел ranking pairs должен лежать в диапазоне 0–10000")
    from planner.runtime.provenance import software_manifest
    from planner.plugins.training.graph_transformer.data.manifests import (
        finalize_manifest,
        source_metadata,
    )
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    gate = VersionGate(teachers.configuration.get('version_policy'), software_manifest(planner=planner))
    statistics = {key: RunningStatistics() for key in ("node", "edge", "state")}
    from planner.plugins.training.graph_transformer.inference.graph_size_ood import (
        add_graph,
        empty_ranges,
    )
    validation_graph_size = empty_ranges()
    target_statistics, types, scenarios, constraints = {}, set(), set(), set()
    splits, families, sources, seeds, definitions = {}, {}, {}, set(), {}
    prefixes = rollouts = native_calls = 0
    measured_by_split = {}
    head_sources = {}
    descriptor = tempfile.NamedTemporaryFile(prefix="episode-index-", suffix=".sqlite", dir=planner.run_directory, delete=False)
    path = Path(descriptor.name)
    descriptor.close()
    database = sqlite3.connect(path)
    database.execute("CREATE TABLE episodes (id TEXT PRIMARY KEY, instance TEXT, split TEXT, ref TEXT, metrics TEXT, directions TEXT)")
    database.execute("CREATE INDEX instance_episodes ON episodes(instance)")
    try:
        from planner.plugins.training.graph_transformer.data.partitions import PartitionIndex
        partitions = PartitionIndex(database)
        metadata = source_metadata(planner, teachers.instances_ref, validate_input=partitions.add)
        families.update(partitions.families())
        def episodes():
            nonlocal prefixes, rollouts, native_calls
            for row in iter_records(planner, by_role(teachers, "plans-index")):
                # Квота была назначена до L3. Не фильтруем ошибки/неуспехи по outcome.
                include = row.get('include_in_dataset', True)
                if type(include) is not bool:
                    raise PlannerError('TRAINING_SAMPLING_INVALID', 'include_in_dataset должен быть boolean')
                if not include:
                    continue
                if gate.policy['mode'] == 'pinned':
                    from planner.plugins.training.graph_transformer.data.instance_contract import (
                        read_instance,
                    )
                    from planner.plugins.training.graph_transformer.environment.registry import (
                        training_domain,
                    )
                    plan_record = read_json(planner, row['reference'])
                    saved_instance = read_instance(planner, plan_record['instance_ref'])
                    scenario_id = saved_instance['scenario_type']
                    gate.adapter(scenario_id, training_domain(scenario_id, plugins=planner.registry.application_plugins()))
                    if row.get('evaluation_ref'):
                        gate.label(read_json(planner, row['evaluation_ref']), scenario_id)
                    del plan_record, saved_instance
                episode = episode_record(planner, row)
                partitions.check_episode(row, episode)
                from planner.plugins.training.graph_transformer.data.episode_contract import (
                    validate_episode,
                )
                validate_episode(episode)
                from planner.plugins.training.graph_transformer.metrics.label_sources import (
                    add_sources,
                )
                add_sources(head_sources, episode)
                for name, definition in episode["objective_definitions"].items():
                    if name in definitions and definition != definitions[name]:
                        raise PlannerError("DATASET_OBJECTIVE_CONFLICT", "Одно имя objective имеет разные определения/единицы")
                    definitions[name] = definition
                split, family = episode["split"], episode["family_id"]
                if family in families and families[family] != split:
                    raise PlannerError("TRAINING_SPLIT_LEAKAGE", "Семейство встречается в нескольких splits")
                families[family] = split
                splits[split] = splits.get(split, 0) + 1
                generator = episode["generator"]["engine_id"]
                sources[generator] = sources.get(generator, 0) + 1
                seeds.add(episode["generator"]["seed"])
                prefixes += len(episode["teacher_actions"])
                rollouts += bool(row.get("evaluation_ref"))
                if episode["simulation_success"] is not None:
                    measured_by_split[split] = measured_by_split.get(split, 0) + 1
                native_calls += (episode["simulation_summary"] or {}).get("full_native_calls", 0)
                if split == "train":
                    # Каждый static graph нормируется ровно один раз, даже если у него много restarts.
                    seen = database.execute("SELECT 1 FROM episodes WHERE instance=? LIMIT 1", (row["instance_id"],)).fetchone()
                    if not seen:
                        graph = read_json(planner, episode["instance_ref"])["graph"]
                        require_graph_schema(graph)
                        statistics["node"].add(graph["node_features"])
                        statistics["edge"].add(graph["edge_features"])
                        types.update(graph["node_types"]); scenarios.add(graph["scenario"]); constraints.update(graph["constraint_types"])
                    statistics["state"].add(episode["state_trace_summary"])
                    for name, value in episode["metrics"].items():
                        target_statistics.setdefault(name, RunningStatistics()).add([[value]])
                elif split == 'validation':
                    seen = database.execute("SELECT 1 FROM episodes WHERE instance=? LIMIT 1", (row['instance_id'],)).fetchone()
                    if not seen:
                        graph = read_json(planner, episode['instance_ref'])['graph']
                        require_graph_schema(graph)
                        add_graph(validation_graph_size, graph)
                ref = publish_json(planner, "training-episode", episode)
                database.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?)", (episode["episode_id"], episode["instance_id"], split,
                                 json.dumps(ref.to_dict()), json.dumps(episode["metrics"]), json.dumps(episode["objective_directions"])))
                control_progress(planner, stage="build_dataset", episodes=sum(splits.values()), prefixes=prefixes)
                yield {"episode_id": episode["episode_id"], "instance_id": episode["instance_id"], "split": split, "reference": ref.to_dict()}

        episodes_ref, count = publish_records(planner, "episodes-index", episodes())
        database.commit()

        def prefix_records():
            for row in iter_records(planner, episodes_ref):
                episode = read_json(planner, row["reference"])
                for index in range(len(episode["teacher_actions"])):
                    yield {"episode_id": row["episode_id"], "step_index": index, "split": row["split"]}

        prefixes_ref, _ = publish_records(planner, "prefix-index", prefix_records())

        def ranking_records():
            # SQLite join обходит пары лениво. Ограничение на instance предотвращает
            # материализацию квадратичного числа почти одинаковых restarts.
            query = """SELECT a.instance,a.id,a.ref,a.metrics,a.directions,b.id,b.ref,b.metrics,a.split
                       FROM episodes a JOIN episodes b ON a.instance=b.instance AND a.id<b.id
                       ORDER BY a.instance,a.id,b.id"""
            current, used = None, 0
            for instance, aid, aref, ametric, direction, bid, bref, bmetric, split in database.execute(query):
                if current != instance:
                    current, used = instance, 0
                if used >= max_pairs_per_instance:
                    continue
                a, b, directions = json.loads(ametric), json.loads(bmetric), json.loads(direction)
                names = sorted(directions)
                if not names or any(name not in a or name not in b for name in names):
                    continue
                delta = [(a[name] - b[name]) * (1 if directions[name] == "max" else -1) for name in names]
                if all(value >= 0 for value in delta) and any(value > 0 for value in delta):
                    better, worse = (aid, aref), (bid, bref)
                elif all(value <= 0 for value in delta) and any(value < 0 for value in delta):
                    better, worse = (bid, bref), (aid, aref)
                else:
                    continue  # несравнимые Pareto точки не превращаются в scalar reward
                used += 1
                yield {"instance_id": instance, "split": split, "better_id": better[0], "worse_id": worse[0],
                       "better_ref": json.loads(better[1]), "worse_ref": json.loads(worse[1]),
                       "directions": directions, "relation": "pareto_dominates"}

        ranking_ref, pairs = publish_records(planner, "ranking-index", ranking_records())
        normalization = {key: stat.export() for key, stat in statistics.items()}
        manifest = {"schema_version": "planner-dataset-manifest-1.0", **metadata,
                    "validation_graph_size": validation_graph_size,
                    "episode_count": count, "prefix_count": prefixes, "expensive_label_count": rollouts, "ranking_pair_count": pairs,
                    "expensive_rollout_count": sum(measured_by_split.values()), "measured_by_split": measured_by_split,
                    "full_native_calls": native_calls,
                    "feature_schema": FEATURE_SCHEMA, "action_schema": "goal-order-1.0", "sources": sources,
                    "splits": splits, "family_splits": families, "supported_scenarios": sorted(scenarios),
                    "type_vocabulary": sorted(types), "constraint_types": sorted(constraints), "normalization": normalization,
                    "target_normalization": {name: stat.export() for name, stat in target_statistics.items()},
                    "objective_definitions": definitions,
                    "head_label_sources": head_sources,
                    "random_seeds": sorted(seeds), "sampling_policy": teachers.configuration, "provenance": teachers.provenance,
                    "hashes": {ref.role: ref.sha256 for ref in (teachers.instances_ref, episodes_ref, prefixes_ref, ranking_ref)}}
        manifest = finalize_manifest(planner, manifest)
        manifest_ref = publish_json(planner, "dataset-manifest", manifest)
        return DatasetManifest(name="dataset-" + manifest["dataset_id"][:20], manifest=manifest,
                               artifacts=[teachers.instances_ref, episodes_ref, prefixes_ref, ranking_ref, manifest_ref])
    finally:
        database.close()
        path.unlink(missing_ok=True)
