"""Dataset stages L1/L2: instance families, подключаемый teacher и локальные perturbations.

Сценарий берётся из явного template или соответствующего scenario factory.
Структурный teacher не создаёт SOAP/L4 labels. Дорогая оценка идёт отдельной
стадией через зарегистрированные L3/L4 engines.
"""

import time
from copy import deepcopy

import numpy as np

from planner.runtime.provenance import software_manifest
from planner.domain import ExperimentIntent, ScheduleCandidate, TeacherPlans, TrainingInstances
from planner.errors import PlannerError
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
    require_storage,
)
from planner.plugins.training.graph_transformer.environment.teachers import (
    check_plan,
    perturbation_generator,
    prepare_teacher,
    run_teacher,
)
from planner.storage.local_project_store import atomic_json, digest


def control_progress(planner, **progress):
    """Cooperative cancellation и обновление durable job progress между записями."""
    if planner.control:
        planner.control()
    if planner.progress:
        planner.progress(progress)


def physical_identity(intent):
    """Физическая задача без выбора L1/L2, бюджета поиска и начального приближения.

Это дополнительная проверка точных дубликатов, не статистическое доказательство
независимости families. Физические L3/L4 engines, epoch, noise models, targets,
constraints и единицы сохраняются. Семантически переименованные goal/source ID
автоматически не отождествляются: происхождение family задаёт генератор.
"""
    semantic = intent.to_dict()
    for key in ("name", "seed", "provenance", "payload_refs", "initial_schedule", "decisions"):
        semantic.pop(key, None)
    scenario = semantic["scenario"]
    for key in ("name", "seed", "provenance", "payload_refs"):
        scenario.pop(key, None)
    for key in ("name", "outer", "scheduler", "provenance", "payload_refs"):
        scenario["profile"].pop(key, None)
    for key in ("outer", "scheduler"):
        scenario["profile"].get("config", {}).pop(key, None)
    for key in ("gds", "learned_scheduler", "learned_outer", "max_gds_grid_cells", "suitability_time_scale_s", "description"):
        scenario["config"].pop(key, None)
    scenario["config"].get("transition", {}).pop("max_native_evaluations", None)
    for key in ("name", "provenance", "payload_refs"):
        semantic["goals"].pop(key, None)
    return digest({"schema": "planner-physical-instance-2", "intent": semantic})


def generate_instances(planner, configuration):
    """Каждое family целиком входит в один split; instance хранится единственным blob."""
    require_storage(planner)
    from planner.plugins.training.graph_transformer.data.generation import (
        apply_parameters,
        draw_parameters,
        generation_size,
        validate_inputs,
    )
    size = generation_size(configuration)
    validate_inputs(configuration)
    families = configuration["families"]
    total = size['instance_count']
    seen, physical_splits, passports = set(), {}, {}
    versions = software_manifest(planner=planner)
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    gate = VersionGate(configuration.get('version_policy'), versions)

    def records():
        """Поток instances; только hashes занимают память между итерациями."""
        for family in families:
            rng = np.random.default_rng(family["seed"])
            for index in range(family["instances"]):
                seed = int(rng.integers(0, 2**31 - 1))
                draws = draw_parameters(family, rng)
                intent = ExperimentIntent.from_dict(deepcopy(family["intent"]))
                intent.seed = intent.scenario.seed = seed
                if "objective_names" in family:
                    names = family["objective_names"]
                    available = {item["name"]: item for item in intent.scenario.config.get("objectives", [])}
                    if not names or len(names) != len(set(names)) or set(names) - available.keys():
                        raise PlannerError("TRAINING_GENERATOR_INVALID", "Выбраны неизвестные или повторяющиеся objectives")
                    intent.scenario.config["objectives"] = [available[name] for name in names]
                # Вход восстановлен из явного прототипа пользователя.
                apply_parameters(intent.scenario.config, draws, 'config', copy_inputs=False)
                # Проверяем семантические дубликаты через splits без служебных seed/name.
                semantic_hash = physical_identity(intent)
                previous = physical_splits.setdefault(semantic_hash, family["split"])
                if previous != family["split"]:
                    raise PlannerError("TRAINING_SPLIT_LEAKAGE", "Одинаковая физическая задача попала в разные splits")
                instance_id = digest({"family": family["family_id"], "index": index, "intent": intent.to_dict()})
                if instance_id in seen:
                    raise PlannerError("TRAINING_INSTANCE_DUPLICATE", "Повтор instance_id")
                seen.add(instance_id)
                intent.name = "instance-" + instance_id[:20]
                from planner.plugins.training.graph_transformer.data.instance_contract import (
                    build_instance,
                )
                from planner.plugins.training.graph_transformer.environment.registry import (
                    training_domain,
                )
                gate.adapter(intent.scenario.scenario, training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins()))
                if gate.policy['mode'] == 'pinned':
                    for kind in ('scheduler', 'twin', 'observation', 'science'):
                        if getattr(intent.scenario.profile, kind):
                            gate.engine(planner.registry.resolve(kind, intent.scenario))
                instance = build_instance(planner, intent, instance_id=instance_id, family_id=family['family_id'],
                                          split=family['split'], sampled_parameters=draws, passports=passports)
                reference = publish_json(planner, "training-instance", instance)
                control_progress(planner, stage="generate_training_instances", completed=len(seen), total=total)
                yield {"instance_id": instance_id, "family_id": family["family_id"], "split": family["split"], "reference": reference.to_dict()}

    reference, count = publish_records(planner, "instances-index", records())
    return TrainingInstances(name="instances", configuration=configuration, artifacts=[reference],
                             provenance={"versions": versions, "instance_count": count,
                                         "requested_size": size, "family_splits": {f["family_id"]: f["split"] for f in families}})


def solve_teacher(planner, instances, *, restarts, physical_checks=False):
    """Несколько seeds каждого instance; уже завершённые restart не повторяются."""
    require_storage(planner)
    if type(restarts) is not int or restarts < 1 or type(physical_checks) is not bool:
        raise PlannerError("TEACHER_CONFIG_INVALID", "Задайте положительное число teacher restarts и boolean physical_checks")
    reference = by_role(instances, "instances-index")
    directory = planner.run_directory / "teacher-checkpoints"
    directory.mkdir(exist_ok=True)
    versions = software_manifest(planner=planner)
    version = digest(versions)
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    from planner.plugins.training.graph_transformer.environment.registry import training_domain
    gate = VersionGate(instances.configuration.get('version_policy'), versions)
    count = 0

    def records():
        """Result cache находится внутри данного run и зависит от software manifest."""
        nonlocal count
        for row in iter_records(planner, reference):
            from planner.plugins.training.graph_transformer.data.instance_contract import (
                read_instance,
                restore_intent,
            )
            instance = read_instance(planner, row['reference'])
            original = restore_intent(instance)
            gate.adapter(original.scenario.scenario, training_domain(original.scenario.scenario, plugins=planner.registry.application_plugins()))
            if physical_checks:
                gate.engine(planner.registry.resolve('twin', original.scenario))
            for restart in range(restarts):
                seed = original.seed + restart
                prepared, teacher = prepare_teacher(planner, original, seed=seed, restart=restart, physical_checks=physical_checks)
                gate.engine(prepared.engine)
                key = digest({'instance': row['instance_id'], 'instance_sha256': row['reference']['sha256'],
                              'teacher': teacher, 'prepared_intent': prepared.intent.to_dict(), 'versions': version,
                              'version_policy': gate.policy})
                cached = directory / f"{key}.json"
                if cached.is_file():
                    import json
                    record = json.loads(cached.read_text())
                else:
                    started = time.monotonic()
                    result = run_teacher(prepared)
                    # Snapshot/цели общие и хранятся в instance. Автопереходы
                    # сохраняются как дополнительные goals, только если были.
                    source_ids = {g.name for g in original.goals.get_items()}
                    plan = {"plan_id": key, "instance_id": row["instance_id"], "instance_ref": row["reference"],
                            "family_id": row["family_id"], "split": row["split"], "seed": seed,
                            'generator_id': teacher['generator_id'], 'generator': teacher['engine'],
                            'generator_version': teacher['engine']['plugin_version'],
                            'generator_parameters': teacher['parameters'], 'teacher_provenance': teacher,
                            "status": result.status,
                            "actions": [a.to_dict() for a in result.actions],
                            "extra_goals": [g.to_dict() for g in result.goals.get_items() if g.name not in source_ids],
                            "violations": [v.to_dict() for v in result.violations], "diagnostics": result.to_dict()["diagnostics"],
                            "planning_wall_s": time.monotonic() - started,
                            'label_scope': teacher['label_scope']}
                    plan_ref = publish_json(planner, "teacher-plan", plan)
                    record = {"plan_id": key, "instance_id": row["instance_id"], "split": row["split"],
                              "family_id": row["family_id"], "reference": plan_ref.to_dict()}
                    atomic_json(cached, record)
                count += 1
                control_progress(planner, stage="solve_teacher", completed=count)
                yield record

    plans_ref, count = publish_records(planner, "plans-index", records())
    return TeacherPlans(name="teacher-plans", instances_ref=reference, artifacts=[plans_ref],
                        configuration={"teacher_restarts": restarts, "physical_checks": physical_checks, 'version_policy': gate.policy},
                        provenance={"plan_count": count})


def restore_plan(planner, record):
    """Собрать plan из одного общего instance; status не удостоверяется сохранённым JSON."""
    from planner.domain import Action, ObservationGoal
    from planner.plugins.training.graph_transformer.data.instance_contract import (
        read_instance,
        restore_intent,
    )
    instance = read_instance(planner, record['instance_ref'])
    intent = restore_intent(instance)
    from planner.domain.block_decisions import prepare_block_candidate
    intent, rejected = prepare_block_candidate(intent)
    goals = type(intent.goals).from_dict(intent.goals.to_dict())
    for data in record.get("extra_goals", []):
        goals.add(ObservationGoal.from_dict(data))
    plan = ScheduleCandidate(name="dataset-" + record["plan_id"][:20], scenario=intent.scenario.clone(), goals=goals,
                             blocks=[block.clone() for block in intent.blocks],
                             actions=[Action.from_dict(a) for a in record["actions"]], diagnostics=record.get("diagnostics", {}))
    checked = check_plan(planner, plan)
    if rejected is not None:
        # Отрицательный teacher record остаётся записью с исходными действиями;
        # невозможное решение L1 не исчезает при последующем структурном check.
        checked.status, checked.checked_hash = 'INFEASIBLE', None
        checked.violations.extend(v.clone() for v in rejected.violations)
        checked.diagnostics.update(rejected.diagnostics)
    return instance, intent, checked


def perturb_plans(planner, teachers, *, per_plan, seed, move_slots):
    """Локальные move/drop/swap вокруг teacher; locked/past сохраняются."""
    if not 0 <= per_plan <= 100 or move_slots < 1:
        raise PlannerError("PERTURBATION_CONFIG_INVALID", "Неверный бюджет локальных возмущений")
    rng = np.random.default_rng(seed)
    original = by_role(teachers, "plans-index")
    count = 0

    def records():
        """Исходные teacher остаются в наборе; неудачные perturbations тоже сохраняются."""
        nonlocal count
        for row in iter_records(planner, original):
            yield row
            base = read_json(planner, row["reference"])
            _, intent, plan = restore_plan(planner, base)
            free = [i for i, a in enumerate(plan.actions) if not a.locked and a.start_s >= plan.scenario.config.get("past_until_s", 0)]
            if not free:
                continue
            scope = base.get("label_scope", "structural_only")
            physical_checker = None
            if scope == "physical" and per_plan:
                prepared, _ = prepare_teacher(planner, intent, seed=base["seed"],
                                              restart=base["teacher_provenance"]["restart"], physical_checks=True)
                physical_checker = prepared.engine
                twin = planner.registry.resolve("twin", intent.scenario)
            for repeat in range(per_plan):
                changed = plan.clone()
                index = int(rng.choice(free))
                kind = ("move", "drop", "swap")[repeat % 3]
                if kind == "move":
                    offset = int(rng.integers(-move_slots, move_slots + 1)) * plan.scenario.time_quantum_s
                    changed.actions[index].start_s = max(0., changed.actions[index].start_s + offset)
                elif kind == "drop":
                    changed.actions = [a for i, a in enumerate(changed.actions) if i != index]
                elif len(free) > 1:
                    other = int(rng.choice([i for i in free if i != index]))
                    first_start = changed.actions[index].start_s
                    changed.actions[index].start_s = changed.actions[other].start_s
                    changed.actions[other].start_s = first_start
                if physical_checker is None:
                    changed = check_plan(planner, changed)
                else:
                    from planner.runtime.scheduling import run_scheduler
                    changed = run_scheduler(physical_checker, "check", changed, twin=twin)
                data = deepcopy(base)
                data.update(actions=[a.to_dict() for a in changed.actions], status=changed.status,
                            violations=[v.to_dict() for v in changed.violations], generator_id=perturbation_generator(planner, changed.scenario),
                            parent_plan_id=base["plan_id"], perturbation={"kind": kind, "seed": seed, "repeat": repeat},
                            label_scope=scope, planning_wall_s=0.)
                data["plan_id"] = digest({"parent": base["plan_id"], "actions": data["actions"], "seed": seed, "repeat": repeat})
                ref = publish_json(planner, "perturbed-plan", data)
                count += 1
                control_progress(planner, stage="perturb_plans", completed=count)
                # Новый план не наследует физические labels прежних действий.
                yield {**{key: value for key, value in row.items() if key not in ('evaluation_ref', 'execution_ref', 'l3_evaluation_ref')},
                       'plan_id': data['plan_id'], 'reference': ref.to_dict()}

    reference, total = publish_records(planner, "plans-index", records())
    return TeacherPlans(name="perturbed-plans", instances_ref=teachers.instances_ref, artifacts=[reference],
                        configuration=teachers.configuration | {"perturbations_per_plan": per_plan, "perturbation_seed": seed},
                        provenance={"plan_count": total, "perturbations": count})


def select_simulation_batch(planner, teachers, *, max_rollouts, per_instance, sampling_mix=None):
    """Отбор episodes и L3 по источникам; без mix все планы остаются в dataset."""
    from planner.plugins.training.graph_transformer.data.sampling import (
        choose,
        counters,
        validate_mix,
    )
    if any(type(value) is not int or value < 0 for value in (max_rollouts, per_instance)):
        raise PlannerError("SIMULATION_BUDGET_INVALID", "Квоты rollout — неотрицательные целые числа")
    mix = validate_mix(sampling_mix)
    require_storage(planner)
    selected, counts = 0, {}

    def records():
        """Исходные записи сохраняются; eligibility назначается до L3 outcomes."""
        nonlocal selected
        with counters(planner.run_directory) as database:
            for row in iter_records(planner, by_role(teachers, "plans-index")):
                plan = read_json(planner, row["reference"])
                generator = plan['generator_id']
                keep, simulate = choose(database, row['instance_id'], generator, mix=mix,
                                        per_instance=per_instance, remaining=max_rollouts - selected)
                selected += int(simulate)
                used = counts.setdefault(generator, {'available': 0, 'dataset': 0, 'simulation': 0})
                used['available'] += 1
                used['dataset'] += int(keep)
                used['simulation'] += int(simulate)
                control_progress(planner, stage='select_simulation_batch', selected_rollouts=selected,
                                 completed=sum(item['available'] for item in counts.values()))
                yield {**row, 'include_in_dataset': keep, 'simulate': simulate}

    reference, total = publish_records(planner, "plans-index", records())
    return TeacherPlans(name="simulation-batch", instances_ref=teachers.instances_ref, artifacts=[reference],
                        configuration=teachers.configuration | {"simulation_budget": max_rollouts, "per_instance_generator": per_instance,
                                                               'sampling_mix': mix},
                        provenance={"plan_count": total, "selected_rollouts": selected, 'sampling_counts': counts})
