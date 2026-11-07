"""Training §§27–28: imitation → measured outcomes → Pareto ranking для L1/L2.

Один graph encode на целую episode. Checkpoints — tensor state_dict, загрузка
weights_only; dataset/нормировка/версии закрепляются hashes в ModelContract.
L1 value обучается на тех же измеренных episode/ranking labels отдельной
головой. Формат parent/population/child из §29 здесь пока не потребляется.
"""

import math
import random
import time

import torch
from torch.nn import functional as F

from mission_planner.app.provenance import software_manifest
from mission_planner.domain import TrainingRun
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json, read_json, require_storage
from mission_planner.plugins.training.graph_transformer.data.episodes import unpack_masks
from mission_planner.plugins.training.graph_transformer.data.production import control_progress
from mission_planner.plugins.training.graph_transformer.learning import checkpoints
from mission_planner.plugins.training.graph_transformer.learning.optimization import (
    GradientBatch,
    loss_weight,
    make_optimizer,
    optimization_configuration,
    training_schedule,
)
from mission_planner.plugins.training.graph_transformer.metrics.label_sources import trained_usage
from mission_planner.plugins.training.graph_transformer.model.network import (
    PRODUCTION_ARCHITECTURE,
    PlannerNetwork,
    tensor_graph,
    tensor_states,
)
from mission_planner.storage.local_project_store import digest

STAGES = ("gds_imitation_pretrain", "simulator_value_training", "pairwise_ranking")


def shuffled_records(records, seed, buffer_size):
    """Воспроизводимое bounded-buffer перемешивание без списка всех episodes."""
    rng, buffer = random.Random(seed), []
    for record in records:
        buffer.append(record)
        if len(buffer) >= buffer_size:
            yield buffer.pop(rng.randrange(len(buffer)))
    while buffer:
        yield buffer.pop(rng.randrange(len(buffer)))


def episode_forward(planner, model, manifest, episode, *, policy=False, device="cpu", budget=None):
    """Восстановить только один instance и компактные states текущей episode."""
    from mission_planner.plugins.training.graph_transformer.data.instance_contract import read_instance
    graph = read_instance(planner, episode['instance_ref'])['graph']
    from mission_planner.plugins.training.graph_transformer.model.graph import require_graph_schema
    require_graph_schema(graph)
    budget = budget or {"max_nodes": 20000, "max_edges": 250000, "max_policy_cells": 20000000}
    if (len(graph["node_features"]) > budget["max_nodes"] or len(graph["edges"]) > budget["max_edges"] or
            len(episode["teacher_actions"]) * (len(graph["goal_ids"]) + 1) > budget["max_policy_cells"]):
        raise PlannerError("TRAINING_BUDGET", "Episode превышает размер graph/decoder budget; используйте блоки")
    from mission_planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
    validate_episode(episode, graph=graph)
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import validate_sources
    validate_sources(episode, manifest)
    inputs = tensor_graph(graph, manifest["normalization"], manifest["type_vocabulary"], device)
    states = tensor_states(episode["state_trace_summary"], manifest["normalization"], device)
    targets = torch.tensor(episode["teacher_actions"], dtype=torch.long, device=device)
    masks = unpack_masks(episode["valid_action_masks"]) if policy else None
    # Пустая маска — отрицательный value sample, а не повод разрешить EOS.
    use_policy = policy and masks.any(axis=1).all() and any(episode["policy_eligible"])
    output = model(inputs, states, targets[:-1], torch.tensor(masks, dtype=torch.bool, device=device) if use_policy else None)
    return output, targets


def episode_loss(planner, model, manifest, episode, stage, configuration, device):
    """Сумма доступных losses; усреднение prefix внутри BCE/MSE, но не голов.

Imitation суммируется по допустимым действиям (§27.1). Loss обучения является
скаляром; сам вектор научных/инженерных целей не сворачивается в reward.
"""
    output, targets = episode_forward(planner, model, manifest, episode,
                                     policy=stage == STAGES[0], device=device, budget=configuration.get("episode_budget"))
    terms, metrics, used_heads = [], {}, set()
    if stage == STAGES[0] and "policy_log_probability" in output:
        eligible = torch.tensor(episode["policy_eligible"], dtype=torch.bool, device=device)
        # Training §27.1: сумма по допустимым teacher actions. Число других
        # labels не меняет вес policy или отдельной outcome-компоненты.
        weight = loss_weight(configuration, 'policy')
        if weight > 0:
            loss = F.nll_loss(output["policy_log_probability"][eligible], targets[eligible], reduction='sum')
            terms.append(weight * loss); metrics["policy_nll"] = float(loss.detach())
            used_heads.add('policy')
        if configuration.get("continuous_loss_weight", 0.) > 0:
            instance = read_json(planner, episode["instance_ref"])
            record = read_json(planner, episode["plan_ref"])
            ids = {name: i for i, name in enumerate(instance["graph"]["goal_ids"])}
            actions = [a for a in record["actions"] if a["goal_id"] in ids]
            if actions:
                indices = torch.tensor([ids[a["goal_id"]] for a in actions], device=device)
                values = torch.tensor([a["start_s"] / instance["graph"]["horizon_s"] for a in actions], device=device)
                mu, scale = output["start_fraction_mean"][indices], output["start_fraction_log_scale"][indices]
                nll = (.5 * ((values - mu) / scale.exp()) ** 2 + scale + .5 * math.log(2 * math.pi)).mean()
                terms.append(configuration["continuous_loss_weight"] * nll)
                metrics["continuous_nll"] = float(nll.detach())
    elif stage == STAGES[1]:
        for role in ("l2_values", "l1_values"):
            values = output[role]
            classification = [episode["structural_feasible"], episode["simulation_success"]]
            names = ('p_structural_feasible', 'p_simulation_success')
            available = [i for i, value in enumerate(classification) if value is not None
                         and loss_weight(configuration, 'outcome', names[i]) > 0]
            used_heads.update(('p_structural_feasible', 'p_simulation_success')[i] for i in available)
            classification_terms = []
            for index in available:
                target = values.new_full((len(values),), float(classification[index]))
                loss = F.binary_cross_entropy_with_logits(values[:, index], target)
                terms.append(loss_weight(configuration, 'outcome', names[index]) * loss)
                classification_terms.append(loss)
            if classification_terms:
                metrics[role + "_classification"] = float(torch.stack(classification_terms).sum().detach())
            for index, head in enumerate(model.regression_heads):
                if head not in episode["metrics"] or loss_weight(configuration, 'outcome', head) == 0:
                    continue
                used_heads.add(head)
                stats = manifest["target_normalization"][head]
                target = (episode["metrics"][head] - stats["mean"][0]) / stats["scale"][0]
                loss = F.mse_loss(values[:, 2 + index], values.new_full((len(values),), target))
                terms.append(loss_weight(configuration, 'outcome', head) * loss)
                metrics[role + ":" + head] = float(loss.detach())
    metrics['_label_heads'] = sorted(used_heads)
    return (torch.stack(terms).sum() if terms else None), metrics


def pair_loss(planner, model, manifest, pair, configuration, device):
    """Каждый сравниваемый objective имеет своё направление и head, без весов reward."""
    a, b = read_json(planner, pair["better_ref"]), read_json(planner, pair["worse_ref"])
    from mission_planner.plugins.training.graph_transformer.data.partitions import require_episode_split
    for episode, key in ((a, 'better_id'), (b, 'worse_id')):
        require_episode_split(episode, pair['split'], episode_id=pair[key], instance_id=pair['instance_id'],
                              families=manifest['family_splits'])
    first, _ = episode_forward(planner, model, manifest, a, device=device, budget=configuration.get("episode_budget"))
    second, _ = episode_forward(planner, model, manifest, b, device=device, budget=configuration.get("episode_budget"))
    terms, used_heads = [], []
    for name, direction in pair["directions"].items():
        if (name not in model.regression_heads or a["metrics"][name] == b["metrics"][name]
                or loss_weight(configuration, 'ranking', name) == 0):
            continue
        column = model.regression_heads.index(name) + 2
        used_heads.append(name)
        sign = 1 if direction == "max" else -1
        for role in ("l1_values", "l2_values"):
            terms.append(loss_weight(configuration, 'ranking', name) *
                         F.softplus(-sign * (first[role][-1, column] - second[role][-1, column])))
    loss = torch.stack(terms).sum() if terms else None
    return loss, {"ranking_nll": float(loss.detach()), '_label_heads': used_heads} if loss is not None else {}


def run_epoch(planner, model, optimizer, dataset, manifest, config, limits, *, stage, split, epoch, seed, device):
    """Одна эпоха потока записей; labels учитываются после успешного batch step.

    Graphs одной записи (episode или пары) освобождаются до следующей. Неполный batch
    усредняется по фактическому числу losses; ошибка/отмена очищает gradients.
    """
    from mission_planner.plugins.training.graph_transformer.data.partitions import (
        require_episode_split,
        training_rows,
    )
    ranking = stage == STAGES[2]
    rows = training_rows(planner, dataset, split, ranking=ranking)
    train = split == "train"
    if train:
        rows = shuffled_records(rows, seed + epoch, limits["shuffle_buffer"])
    model.train(train)
    loss_sum, count, sums, counts, label_counts = 0., 0, {}, {}, {}
    def check():
        if planner.control is not None:
            planner.control()
    batch = GradientBatch(model, optimizer, size=config['batch_size'], clip_norm=config['gradient_clip_norm'], check=check) if train else None
    def record_usage(used):
        for head, number in used.items():
            label_counts[head] = label_counts.get(head, 0) + number
    try:
        with torch.set_grad_enabled(train):
            for row in rows:
                control_progress(planner, stage=stage, epoch=epoch, split=split, completed=count)
                record = row if ranking else read_json(planner, row["reference"])
                if not ranking:
                    require_episode_split(record, split, episode_id=row['episode_id'], instance_id=row['instance_id'],
                                          families=manifest['family_splits'])
                loss, metrics = (pair_loss(planner, model, manifest, record, config, device) if ranking else
                                 episode_loss(planner, model, manifest, record, stage, config, device))
                if loss is None:
                    continue
                if not torch.isfinite(loss):
                    raise PlannerError("TRAINING_NONFINITE", "Loss неконечен; checkpoint не опубликован")
                heads_used = metrics.pop('_label_heads', [])
                if train:
                    record_usage(batch.add(loss, heads_used))
                else:
                    record_usage({head: 1 for head in set(heads_used)})
                count += 1; loss_sum += float(loss.detach())
                for key, value in metrics.items():
                    sums[key] = sums.get(key, 0.) + value; counts[key] = counts.get(key, 0) + 1
                # Граф этого эпизода больше не нужен до обработки следующего.
                del loss
                if count >= limits["max_training_steps" if train else "max_validation_steps"]:
                    break
            if train:
                record_usage(batch.flush())
    finally:
        if batch is not None:
            batch.discard()
    if not count:
        raise PlannerError("TRAINING_LABELS_EMPTY", "Стадия не имеет доступных labels/pairs", stage=stage, split=split)
    return {"loss": loss_sum / count, "samples": count, 'label_counts': label_counts,
            'optimizer_steps': batch.steps if train else 0, 'batch_size': config['batch_size'],
            "heads": {key: value / counts[key] for key, value in sums.items()}}


def train_model(planner, dataset, configuration):
    """Запуск MSB worker; resume на границе epoch с точным optimizer/RNG state."""
    from datetime import datetime, timezone
    attempt_started_at = datetime.now(timezone.utc).isoformat()
    require_storage(planner)
    manifest = dataset.manifest
    from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_artifacts
    validate_dataset_artifacts(dataset)
    from mission_planner.plugins.training.graph_transformer.model.graph import FEATURE_SCHEMA
    if manifest.get("feature_schema") != FEATURE_SCHEMA:
        raise PlannerError("TRAINING_SCHEMA_UNSUPPORTED", "Пересоздайте dataset для текущей схемы признаков перед обучением")
    if digest(read_json(planner, by_role(dataset, "dataset-manifest"))) != digest(manifest):
        raise PlannerError("DATASET_MANIFEST_MISMATCH", "Dataset contract не совпадает с immutable artifact")
    from mission_planner.plugins.training.graph_transformer.data.partitions import require_training_splits
    require_training_splits(manifest)
    from mission_planner.plugins.training.graph_transformer.model.contracts import (
        build_model_contract,
        dataset_simulator_requirements,
    )
    simulator_requirements = dataset_simulator_requirements(planner, dataset)
    if not isinstance(configuration, dict):
        raise PlannerError('TRAINING_CONFIG_INVALID', 'Конфигурация обучения должна быть JSON объектом')
    heads = configuration.get('regression_heads', sorted(manifest['target_normalization']))
    config = optimization_configuration(configuration, heads)
    stages, limits = training_schedule(config, STAGES)
    torch.set_num_threads(limits["cpu_threads"])
    seed, device = int(config["seed"]), config.get("device", "cpu")
    if device not in ("cpu", "cuda") or (device == "cuda" and not torch.cuda.is_available()):
        raise PlannerError("TRAINING_DEVICE_UNAVAILABLE", "Указанный вычислитель недоступен")
    torch.manual_seed(seed)
    if device == "cuda":
        torch.cuda.manual_seed_all(seed)
    torch.use_deterministic_algorithms(bool(config.get("deterministic", True)))
    heads = config.get("regression_heads", sorted(manifest["target_normalization"]))
    if any(head not in manifest["target_normalization"] for head in heads) or len(heads) != len(set(heads)):
        raise PlannerError("TRAINING_HEAD_UNAVAILABLE", "Head не имеет train labels либо повторяется")
    architecture = config.get("architecture", PRODUCTION_ARCHITECTURE)
    # Проверить память до выделения весов/optimizer state, даже для входа из UI.
    with torch.device("meta"):
        shape_model = PlannerNetwork(architecture, manifest["type_vocabulary"], heads)
    parameter_count = sum(p.numel() for p in shape_model.parameters())
    del shape_model
    if parameter_count > config["max_parameters"]:
        raise PlannerError("TRAINING_BUDGET", "Модель превышает разрешённое число параметров", parameters=parameter_count)
    versions = software_manifest(planner=planner)
    identity = digest({"configuration": config, "dataset": manifest["dataset_id"], "versions": versions})
    directory = planner.run_directory / ("training-" + identity[:24])
    directory.mkdir(exist_ok=True)
    epoch_plan = [stage['name'] for stage in stages for _ in range(stage['epochs'])]
    progress = checkpoints.EpochCheckpoints(directory, identity, epoch_plan)
    saved = progress.load()
    model = PlannerNetwork(architecture, manifest["type_vocabulary"], heads).to(device)
    optimizer = make_optimizer(model, config)
    history, completed, best = [], 0, {}
    previous_context, resumed = None, saved is not None
    if resumed:
        model.load_state_dict(saved['model']); optimizer.load_state_dict(saved['optimizer'])
        torch.set_rng_state(saved['rng_cpu'])
        if device == 'cuda':
            torch.cuda.set_rng_state_all(saved['rng_cuda'])
        history, completed, best = saved['history'], saved['epoch_index'], saved['best']
        previous_context = saved.get('training_result_context')
    # Не удерживать отдельный загруженный state_dict всю следующую эпоху.
    del saved
    from mission_planner.plugins.training.graph_transformer.workflow.results import (
        begin_training_context,
        training_hardware,
    )
    context = begin_training_context(planner, dataset, config, versions, training_hardware(torch, device),
                                     previous=previous_context, resumed=resumed, attempt_started_at=attempt_started_at)
    started = time.monotonic()
    epoch_index = 0


    for stage in stages:
        if stage["name"] == STAGES[1] and any(not manifest["measured_by_split"].get(split) for split in ("train", "validation")):
            raise PlannerError("TRAINING_LABELS_EMPTY", "Value stage требует measured L3 outcomes в train и validation")
        for _ in range(stage["epochs"]):
            epoch_index += 1
            if epoch_index <= completed:
                continue
            train = run_epoch(planner, model, optimizer, dataset, manifest, config, limits,
                              stage=stage["name"], split="train", epoch=epoch_index, seed=seed, device=device)
            validation = run_epoch(planner, model, optimizer, dataset, manifest, config, limits,
                                   stage=stage["name"], split="validation", epoch=epoch_index, seed=seed, device=device)
            history.append({"stage": stage["name"], "epoch": epoch_index, "train": train, "validation": validation})
            best, _ = checkpoints.history_selection(history, epoch_plan)
            progress.commit({'identity': identity, 'model': model.state_dict(), 'optimizer': optimizer.state_dict(),
                             'rng_cpu': torch.get_rng_state(),
                             'rng_cuda': torch.cuda.get_rng_state_all() if device == 'cuda' else [],
                             'history': history, 'best': best, 'epoch_index': epoch_index,
                             'training_result_context': context})
    # Выбранная эпоха известна из подтверждённой metadata: не читать её веса
    # повторно рядом с моделью и optimizer, которые ещё находятся в памяти.
    chosen = progress.selected
    best_path = directory / chosen['file']['path']
    weights_ref = planner.artifact_store.put_artifact_file(planner.project.name, best_path, role='model-weights', media_type='application/octet-stream')
    resume_ref = planner.artifact_store.put_artifact_file(planner.project.name, progress.resume_path, role='training-resume', media_type='application/octet-stream')
    contract = build_model_contract(manifest, architecture=architecture, parameter_count=parameter_count,
        heads=heads, stages=stages, identity=identity, weights_sha256=weights_ref.sha256,
        versions=versions, selected=chosen, simulator_requirements=simulator_requirements,
        head_usage=trained_usage(history, chosen['epoch']))
    contract_ref = publish_json(planner, "model-contract", contract)
    context["run_metadata"]["finished_at"] = datetime.now(timezone.utc).isoformat()
    metrics = {"history": history, "best": best, "wall_s": time.monotonic() - started, "parameters": parameter_count}
    metrics_ref = publish_json(planner, "training-metrics", metrics)
    return TrainingRun(name="training-" + identity[:24], config=config, dataset_manifest=manifest,
                       metrics=metrics, provenance={"training_result_context": context},
                       artifacts=[weights_ref, resume_ref, contract_ref, metrics_ref, by_role(dataset, "dataset-manifest")], state="COMPLETE")
