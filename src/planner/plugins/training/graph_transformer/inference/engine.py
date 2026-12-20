"""Learned L2: proposals/search с подключаемым baseline и внешним repair.

Model output — предложение и прогноз, не physical certificate. Все результаты
проходят исходный solver/checker; ошибочная/OOD модель явно уступает ему управление.
"""

import math
import pickle
import time
from copy import deepcopy

import numpy as np
import torch

from planner.domain import DynamicConstraintFeedback, ScheduleCandidate
from planner.errors import PlannerError, error_name
from planner.ports.schema import finite_number
from planner.plugins.scheduler.optimization.statistics import measured_search
from planner.plugins.training.core import control_progress
from planner.plugins.training.core.storage import by_role, read_json
from planner.plugins.training.graph_transformer.environment.runtime import runtime_scheduler
from planner.plugins.training.graph_transformer.environment.teachers import (
    prepare_teacher,
    run_teacher,
)
from planner.plugins.training.graph_transformer.model.graph import build_graph, prefix_state
from planner.plugins.training.graph_transformer.model.network import (
    PlannerNetwork,
    tensor_graph,
    tensor_states,
)
from planner.storage.local_project_store import file_digest, safe_path

MODES = ("neural_proposal_gds_repair", "neural_guided_search", "teacher_assist")


def inference_budget(configuration, name, default=None, *, maximum):
    """Квоты проверяются до выделения тензоров, без округления и преобразования bool в int."""
    value = configuration.get(name, default)
    if type(value) is not int or not 1 <= value <= maximum:
        raise PlannerError("INFERENCE_BUDGET", "Нужна положительная целочисленная квота", field=name, maximum=maximum)
    return value


def model_call(function, *args, **kwargs):
    """Только ошибки исполнения сети; solver и отмена задания сюда не входят."""
    try:
        return function(*args, **kwargs)
    except PlannerError:
        raise
    except (RuntimeError, ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, EOFError, pickle.UnpicklingError) as error:
        raise PlannerError("MODEL_INFERENCE_FAILED", "Не удалось исполнить модель", error_type=type(error).__name__) from error


def _load_bundle(planner, entry, **limits):
    """Только отказы модели разрешают fallback. Не держать traceback при работе solver."""
    try:
        return model_call(ModelBundle, planner, entry, **limits), None
    except PlannerError as error:
        if not error.symbol.startswith('MODEL_'):
            raise
        return None, error.code


def value_preferences(contract, intent, configuration):
    """Заданные пользователем objectives, доступные measured heads и направления."""
    directions = {"objective:" + item["name"]: item["direction"] for item in intent.scenario.config.get("objectives", [])}
    preference = configuration.get("objective_preference")
    # Проверить настройки отдельно от прогнозов, до первого вызова solver/сети.
    preference_score({"metrics": dict.fromkeys(directions, 0.)}, preference, directions)
    if ("simulator_value_training" not in contract.get("trained_stages", []) or
            any(not contract["head_label_sources"].get(head, {}).get("trained", False) for head in preference)):
        raise PlannerError("MODEL_HEAD_UNTRAINED", "Выбранные value heads не обучались на измеренных labels")
    return preference, directions


def decoded_values(contract, values):
    """Денормировка только обученных heads; неконечный прогноз не ранжируется."""
    if (not isinstance(values, torch.Tensor) or not values.is_floating_point() or
            values.shape != (2 + len(contract["regression_heads"]),)):
        raise PlannerError("MODEL_PREDICTION_INVALID", "Неверная форма value vector")
    result = {"metrics": {}, "head_label_sources": contract["head_label_sources"]}
    for index, name in enumerate(("p_structural_feasible", "p_simulation_success", *contract["regression_heads"])):
        trained = contract["head_label_sources"][name]["trained"]
        value = float(values[index]) if trained else None
        if trained and not math.isfinite(value):
            raise PlannerError("MODEL_PREDICTION_INVALID", "Неконечный прогноз", head=name)
        if index < 2:
            result[name] = float(values[index].sigmoid()) if trained else None
        elif trained:
            stats = contract["target_normalization"][name]
            value = value * stats["scale"][0] + stats["mean"][0]
            if not math.isfinite(value):
                raise PlannerError("MODEL_PREDICTION_INVALID", "Переполнение денормировки", head=name)
            result["metrics"][name] = value
    return result


def last_values(contract, output, role="l2_values"):
    """Проверить форму выхода сети до доступа к последнему prefix."""
    values = output.get(role) if isinstance(output, dict) else None
    if not isinstance(values, torch.Tensor) or values.ndim != 2 or len(values) == 0:
        raise PlannerError("MODEL_PREDICTION_INVALID", "Модель не вернула value sequence", role=role)
    return decoded_values(contract, values[-1])


class ModelBundle:
    """Проверенные immutable contract/state_dict; никакого import по пути из проекта."""

    def __init__(self, planner, entry, *, max_parameters=80000000, max_weight_bytes=1024**3):
        self.entry = entry
        self.contract = read_json(planner, by_role(entry, "model-contract"))
        if self.contract != entry.contract:
            raise PlannerError("MODEL_CONTRACT_MISMATCH", "Registry contract отличается от закреплённого artifact")
        contract = self.contract
        from planner.plugins.training.graph_transformer.model.contracts import validate_model_contract
        validate_model_contract(contract)
        reference = by_role(entry, "model-weights")
        path = safe_path(planner.artifact_store.project_path(planner.project.name), reference.relative_path)
        if (reference.sha256 != contract["weights_sha256"] or reference.size_bytes > max_weight_bytes or
                path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256):
            raise PlannerError("MODEL_WEIGHTS_MISMATCH", "Весовые данные повреждены либо превышают бюджет")
        with torch.device("meta"):
            shape_model = PlannerNetwork(contract["architecture_parameters"], contract["type_vocabulary"], contract["regression_heads"])
        count = sum(p.numel() for p in shape_model.parameters())
        if count != contract["parameter_count"] or count > max_parameters:
            raise PlannerError("MODEL_BUDGET", "Размер весов вне model contract/разрешённого бюджета")
        # Проверенный CAS checkpoint отображается в память. Meta модель принимает
        # эти storage непосредственно: нет случайно инициализированной CPU копии
        # и второго полного набора весов при load_state_dict. Только inference;
        # optimizer создаётся отдельным training workflow.
        # PyTorch recipe: recipes/module_load_state_dict_tips.html.
        saved = torch.load(path, map_location="cpu", weights_only=True, mmap=True)
        parameters = saved.get("model") if isinstance(saved, dict) else None
        expected = shape_model.state_dict()
        if not isinstance(parameters, dict) or parameters.keys() != expected.keys():
            raise PlannerError("MODEL_STATE_INVALID", "Набор тензоров checkpoint не соответствует архитектуре")
        for name, value in parameters.items():
            if (not isinstance(value, torch.Tensor) or value.device.type != "cpu" or
                    value.layout != torch.strided or value.shape != expected[name].shape or value.dtype != expected[name].dtype):
                raise PlannerError("MODEL_STATE_INVALID", "Форма или тип тензора checkpoint не соответствует архитектуре", tensor=name)
            # Не создавать булеву копию всей большой матрицы ради isfinite.
            row_size = value[0].numel() if value.ndim and value.shape[0] else 1
            blocks = value.split(max(1, 1024**2 // max(1, row_size))) if value.ndim else (value,)
            if any(not torch.isfinite(block).all() for block in blocks):
                raise PlannerError("MODEL_NONFINITE", "Веса содержат неконечные значения", tensor=name)
        shape_model.load_state_dict(parameters, strict=True, assign=True)
        self.model = shape_model
        self.model.eval()

    def ood(self, graph, *, range_tolerance=0.):
        """Схемы/типы, train features и validation size; score относится только к features."""
        reasons, score, finite_score = [], 0., True
        contract = self.contract
        if graph["scenario"] not in contract["supported_scenarios"]:
            reasons.append("1615_UNSUPPORTED_SCENARIO")
        if graph["schema"] != contract["input_schema"] or graph["domain_version"] != contract["domain_versions"]["scenario_schema"]:
            reasons.append("0319_DOMAIN_VERSION_MISMATCH")
        from planner.plugins.training.graph_transformer.inference.graph_size_ood import (
            assess_graph_size,
        )
        size = assess_graph_size(graph, contract.get('validation_graph_size'))
        if size['reasons']:
            # Проверка счётчиков O(1) предшествует числовой копии features.
            # Неизмеренное расстояние признаков не выдаётся за ноль.
            return {'detected': True, 'score': None, 'reasons': reasons + size['reasons'],
                    'method': 'schema_types_train_features_validation_graph_size',
                    'range_tolerance': range_tolerance, 'graph_size': size, 'features_checked': False}
        if set(graph["node_types"]) - set(contract["type_vocabulary"]):
            reasons.append("1610_UNKNOWN_ACTION_OR_RESOURCE_TYPE")
        if set(graph["constraint_types"]) - set(contract["constraint_types"]):
            reasons.append("1611_UNKNOWN_CONSTRAINT_TYPE")
        for name in ("node", "edge"):
            values = np.asarray(graph[name + "_features"], dtype=float)
            stats = contract["normalization"][name]
            lower, upper, scale = (np.asarray(stats[key]) for key in ("minimum", "maximum", "scale"))
            if values.ndim != 2 or not len(values) or values.shape[1:] != lower.shape:
                reasons.append(name.upper() + "_FEATURE_SHAPE")
                finite_score = False
                continue
            if not np.isfinite(values).all():
                reasons.append(name.upper() + "_FEATURE_NONFINITE")
                finite_score = False
                continue
            with np.errstate(over="ignore"):
                excess = np.maximum(lower - values, values - upper) / scale
            maximum = max(0., float(excess.max()))
            if not np.isfinite(maximum):
                finite_score = False
            score = max(score, maximum)
            if maximum > range_tolerance + 1e-7:
                reasons.append(name.upper() + "_FEATURE_RANGE")
        return {"detected": bool(reasons), "score": score if finite_score else None, "reasons": reasons,
                "method": "schema_types_train_features_validation_graph_size", "range_tolerance": range_tolerance,
                "graph_size": size, 'features_checked': True}


def decode_proposals(planner, bundle, intent, graph, configuration, *, prefix_context=None):
    """Policy beam / value-guided beam с внешними masks и общим static encoder.

    VGBS: Leblond et al., EMNLP 2021, §4.2:
    https://aclanthology.org/2021.emnlp-main.662.pdf
    score = alpha * log_probability / steps + (1-alpha) * predicted_value.
    Это критерий поиска, а не измерение научного результата.
    """
    contract = bundle.contract
    if not contract['head_label_sources']['policy']['trained']:
        raise PlannerError('MODEL_HEAD_UNTRAINED', 'Policy не имеет фактически использованных учебных labels')
    mode = configuration["mode"]
    if mode not in MODES[:2]:
        raise PlannerError("INFERENCE_MODE_UNKNOWN", "Для декодирования нужен режим policy")
    guided = mode == "neural_guided_search"
    width = inference_budget(configuration, "beam_width", 8 if guided else 1, maximum=256)
    top_k = inference_budget(configuration, "top_k", 4 if guided else 1, maximum=256)
    max_expansions = inference_budget(configuration, "max_expansions", maximum=100000)
    max_steps = min(inference_budget(configuration, "max_steps", len(graph["goal_ids"]) + 1,
                                    maximum=100000), len(graph["goal_ids"]) + 1)
    max_nodes = inference_budget(configuration, "max_nodes", 20000, maximum=100000)
    if len(graph["node_features"]) > max_nodes:
        raise PlannerError("INFERENCE_BUDGET", "Размер graph превышает max_nodes")
    minimum_probability = configuration.get("minimum_action_probability", 0.)
    if type(minimum_probability) not in (int, float) or not 0 <= minimum_probability <= 1:
        raise PlannerError("INFERENCE_CONFIG_INVALID", "Probability threshold должен лежать в [0,1]")
    if guided:
        preference, directions = value_preferences(contract, intent, configuration)
        alpha = configuration.get("policy_weight")
        if type(alpha) not in (int, float) or not 0 < alpha < 1:
            raise PlannerError("INFERENCE_CONFIG_INVALID", "Задайте policy_weight строго между 0 и 1")
    from planner.plugins.training.graph_transformer.environment.masks import hard_mask
    model = bundle.model
    plugins = planner.registry.application_plugins()
    inputs = tensor_graph(graph, contract["normalization"], contract["type_vocabulary"])
    prefix = prefix_context['actions'] if prefix_context is not None else []
    positions = {name: index for index, name in enumerate(graph['goal_ids'])}
    states = [prefix_state(intent, prefix[:step], plugins=plugins) for step in range(len(prefix) + 1)]
    if prefix_context is not None:
        states[-1] = prefix_context['state']
    beams = [{"actions": list(prefix), "indices": [positions[action.goal_id] for action in prefix],
              "states": states, "masks": [hard_mask(intent, prefix[:step], plugins=plugins)['mask']
                                          for step in range(len(prefix))], "log_probability": 0.}]
    finished, expansions, completed, value_calls = [], 0, 0, 0

    def keep_best(rows, row):
        # Не накапливать width * top_k длинных prefixes и все завершённые планы.
        rows.append(row)
        rows.sort(key=lambda candidate: candidate["search_score"], reverse=True)
        del rows[width:]

    with torch.inference_mode():
        encoded = model_call(model.encode, inputs)
        for step in range(max_steps):
            candidates = []
            for beam in beams:
                if expansions >= max_expansions:
                    break
                control_progress(planner, stage="neural_search", step=step, expansions=expansions)
                mask = (prefix_context['mask'] if prefix_context is not None and step == 0
                        else hard_mask(intent, beam["actions"], plugins=plugins))
                if not any(mask["mask"]):
                    continue
                states = tensor_states(beam["states"], contract["normalization"])
                masks = torch.tensor([*beam["masks"], mask["mask"]], dtype=torch.bool)
                output = model_call(model, inputs, states, torch.tensor(beam["indices"], dtype=torch.long), masks, encoded=encoded)
                logps = output.get("policy_log_probability") if isinstance(output, dict) else None
                if not isinstance(logps, torch.Tensor) or not logps.is_floating_point() or logps.shape != masks.shape:
                    raise PlannerError("MODEL_PREDICTION_INVALID", "Неверная форма policy vector")
                # Запрет остаётся внешним даже при повреждённом выходе модели.
                logp = logps[-1].masked_fill(~masks[-1], -torch.inf)
                if torch.isnan(logp).any() or (logp > 1e-6).any():
                    raise PlannerError("MODEL_PREDICTION_INVALID", "Некорректные log probabilities")
                count = min(top_k, int(torch.isfinite(logp).sum()))
                values, indices = torch.topk(logp, count)
                for probability, index in zip(values.tolist(), indices.tolist()):
                    if expansions >= max_expansions:
                        break
                    if math.exp(probability) < minimum_probability:
                        continue
                    expansions += 1
                    terminal = index == len(graph["goal_ids"])
                    if terminal:
                        candidate = {**beam, "log_probability": beam["log_probability"] + probability}
                    else:
                        actions = [*beam["actions"], mask["actions"][index]]
                        candidate = {"actions": actions, "indices": [*beam["indices"], index],
                                     "states": [*beam["states"], prefix_state(intent, actions, plugins=plugins)],
                                     "masks": [*beam["masks"], mask["mask"]],
                                     "log_probability": beam["log_probability"] + probability}
                    if guided:
                        control_progress(planner, stage="neural_value", expansions=expansions)
                        if terminal:
                            prediction = last_values(contract, output)
                        else:
                            value_output = model_call(model, inputs, tensor_states(candidate["states"], contract["normalization"]),
                                torch.tensor(candidate["indices"], dtype=torch.long), encoded=encoded)
                            prediction = last_values(contract, value_output)
                            value_calls += 1
                        value = preference_score(prediction, preference, directions)
                        candidate["predicted_value"] = value
                        candidate["search_score"] = alpha * candidate["log_probability"] / (step + 1) + (1 - alpha) * value
                    else:
                        candidate["search_score"] = candidate["log_probability"]
                    if terminal:
                        completed += 1
                        keep_best(finished, candidate)
                    else:
                        keep_best(candidates, candidate)
            beams = candidates
            if not beams or expansions >= max_expansions:
                break
    return finished, {"expansions": expansions, "completed_proposals": completed, "retained_proposals": len(finished),
                      "beam_width": width, "top_k": top_k, "value_calls": value_calls,
                      "ranking": "value_guided_beam" if guided else "policy_log_probability",
                      "budget_exhausted": expansions >= max_expansions}


def value_prediction(bundle, intent, plan, graph, *, role="l2_values", plugins=None, prefix_context=None):
    """Вектор предсказанных outcomes в исходных единицах; не научное измерение."""
    if role not in ("l1_values", "l2_values"):
        raise PlannerError("MODEL_ROLE_INVALID", "Неизвестный value head")
    positions = {name: index for index, name in enumerate(graph["goal_ids"])}
    actions = sorted([a for a in plan.actions if a.goal_id in positions], key=lambda a: a.start_s)
    states = [prefix_state(intent, actions[:step], plugins=plugins) for step in range(len(actions) + 1)]
    if prefix_context is not None:
        from planner.plugins.training.graph_transformer.inference.inference_context import (
            verify_prefix,
        )
        verify_prefix(plan, prefix_context)
        states[len(prefix_context['actions'])] = prefix_context['state']
    contract = bundle.contract
    inputs = tensor_graph(graph, contract["normalization"], contract["type_vocabulary"])
    with torch.inference_mode():
        output = model_call(bundle.model, inputs, tensor_states(states, contract["normalization"]),
                              torch.tensor([positions[a.goal_id] for a in actions], dtype=torch.long))
    return last_values(contract, output, role)


def preference_score(prediction, preference, directions):
    """Только явно заданная пользователем скаляризация; веса имеют обратные единицы метрик."""
    if (not isinstance(preference, dict) or not preference or
            any(name not in directions or directions[name] not in ("min", "max") or not finite_number(value)
                or value < 0 for name, value in preference.items()) or not any(preference.values())):
        raise PlannerError("MODEL_PREFERENCE_REQUIRED", "Для выбора по value задайте положительные веса объявленных objectives")
    if any(name not in prediction["metrics"] for name in preference):
        raise PlannerError("MODEL_HEAD_UNAVAILABLE", "Модель не обучалась выбранному objective")
    if any(not math.isfinite(prediction["metrics"][name]) for name in preference):
        raise PlannerError("MODEL_PREDICTION_INVALID", "Неконечный прогноз objective")
    score = sum(weight * prediction["metrics"][name] * (1 if directions[name] == "max" else -1) for name, weight in preference.items())
    if not math.isfinite(score):
        raise PlannerError("MODEL_PREDICTION_INVALID", "Переполнение заданной скаляризации")
    return score


@measured_search
def infer_schedule(planner, entry, intent, configuration, *, bundle=None, scheduler=None, benchmark=False,
                   prefix_context=None, fallback_policy=None, return_prediction=False):
    """Три режима с mandatory independent physical checker и явным GDS fallback."""
    config = dict(configuration)
    if config.get("mode") not in MODES:
        raise PlannerError("INFERENCE_MODE_UNKNOWN", "Неизвестный режим learned planner")
    if entry.state in ("RETIRED", "REJECTED") or (entry.state != "PRODUCTION" and not (benchmark or intent.scenario.sandbox)):
        raise PlannerError("MODEL_NOT_APPROVED", "Для рабочего сценария нужна PRODUCTION модель; experimental доступна в sandbox/benchmark")
    scheduler = runtime_scheduler(planner, intent.scenario) if scheduler is None else scheduler
    started = time.monotonic()
    tolerance = float(config.get("ood_range_tolerance", 0.))
    if tolerance < 0 or not math.isfinite(tolerance):
        raise PlannerError("INFERENCE_CONFIG_INVALID", "OOD tolerance должна быть конечной и неотрицательной")
    # Допуск проверяется до encoder/graph: повреждённое evidence не требует
    # выделения памяти весов для перехода к прежнему solver.
    reason = None
    if entry.state == "PRODUCTION" and not benchmark:
        from planner.plugins.training.graph_transformer.evaluation.approval import (
            objective_definitions,
            production_approval,
        )
        reason = production_approval(planner, entry, "l2", config, definitions=objective_definitions(intent.scenario))
    admission_failed = bool(reason)
    if not reason:
        from planner.domain.block_decisions import prepare_block_candidate
        intent, rejected = prepare_block_candidate(intent)
        if rejected is not None:
            return rejected
        if not bundle:
            bundle, reason = _load_bundle(planner, entry)
    if reason:
        ood = {"detected": None, "reasons": [reason], "status": "not_evaluated_due_to_admission" if admission_failed else "not_evaluated_due_to_model"}
    else:
        plugins = planner.registry.application_plugins()
        graph = prefix_context['graph'] if prefix_context is not None else build_graph(intent, plugins=plugins)
        ood = bundle.ood(graph, range_tolerance=tolerance)
    stats = {"model_id": entry.contract["model_id"] if reason else bundle.contract["model_id"], "mode": config["mode"], "ood": ood,
             "fallback": {"used": False, "reason": None}, "solver_calls": 0, "structural_teacher_calls": 0, "repair_calls": 0,
             "final_validation_required": True, "predictions": []}
    baseline = None

    def fallback(reason):
        """Сохранённый P0 либо исходный solver с той же конфигурацией и seed."""
        switch = 'on_ood' if error_name(reason) == 'OUT_OF_DISTRIBUTION' else 'on_failure'
        if fallback_policy is not None and not fallback_policy[switch]:
            raise PlannerError('MODEL_FALLBACK_DISABLED', 'Запрос запрещает fallback; непроверенная модель не используется', reason=reason)
        stats["fallback"] = {"used": True, "reason": reason}
        if baseline is not None:
            stats["baseline"]["retained"] = True
            return baseline
        stats["solver_calls"] += 1
        return scheduler.plan(intent)

    if reason or ood["detected"]:
        result = fallback(reason or "0851_OUT_OF_DISTRIBUTION")
    else:
        limit = inference_budget(config, "max_repairs", 1, maximum=256)
        if config["mode"] == "teacher_assist":
            preference, directions = value_preferences(bundle.contract, intent, config)
            restarts = inference_budget(config, "teacher_restarts", maximum=100)
            stats["solver_calls"] += 1
            baseline = scheduler.plan(intent)
            stats["baseline"] = {"name": baseline.name, "status": baseline.status, "retained": False}
            if baseline.status != "FEASIBLE":
                result = fallback("0115_BASELINE_NOT_FEASIBLE")
            else:
                def variants():
                    yield baseline
                    for restart in range(1, restarts + 1):
                        control_progress(planner, stage="teacher_assist", completed=restart - 1, total=restarts)
                        prepared, metadata = prepare_teacher(planner, intent, seed=intent.seed + restart,
                                                             restart=restart, physical_checks=False)
                        stats["solver_calls"] += 1
                        stats["structural_teacher_calls"] += 1
                        plan = run_teacher(prepared)
                        plan.diagnostics['learned_teacher'] = metadata
                        if plan.status == "FEASIBLE":
                            yield plan

                # P0 не меняется. В памяти остаются только варианты, которые
                # могут попасть в ограниченный repair, а не все teacher restarts.
                candidates, baseline_score, failure = [], None, None
                for plan in variants():
                    control_progress(planner, stage="teacher_value", completed=len(stats["predictions"]))
                    try:
                        prediction = value_prediction(bundle, intent, plan, graph, plugins=plugins)
                        score = preference_score(prediction, preference, directions)
                    except PlannerError as error:
                        if error.code not in ("0705_MODEL_INFERENCE_FAILED", "0712_MODEL_PREDICTION_INVALID"):
                            raise
                        failure = error.code
                        break
                    stats["predictions"].append(prediction)
                    if plan is baseline:
                        baseline_score = score
                    elif score > baseline_score:
                        candidates.append((score, plan))
                        candidates.sort(key=lambda row: row[0], reverse=True)
                        del candidates[limit:]
                if failure:
                    result = fallback(failure)
                elif not candidates:
                    stats["baseline"]["retained"] = True
                    result = baseline
                else:
                    result = None
                    for _, plan in candidates:
                        control_progress(planner, stage="teacher_repair", completed=stats["repair_calls"])
                        stats["solver_calls"] += 1
                        stats["repair_calls"] += 1
                        candidate = scheduler.repair(plan.clone(), DynamicConstraintFeedback(name="value-selected"))
                        if candidate.status == "FEASIBLE":
                            result = candidate
                            break
                    if result is None:
                        result = fallback("1621_VALUE_CANDIDATES_FAILED_REPAIR")
        else:
            failure = None
            try:
                proposals, search = decode_proposals(planner, bundle, intent, graph, config,
                    **({'prefix_context': prefix_context} if prefix_context is not None else {}))
            except PlannerError as error:
                if error.code not in ("0705_MODEL_INFERENCE_FAILED", "0712_MODEL_PREDICTION_INVALID"):
                    raise
                failure = error.code
            # После except освобождены traceback и удерживаемые им tensors.
            if failure:
                result = fallback(failure)
            else:
                stats["search"] = search
                result = None
                for proposal in proposals[:limit]:
                    control_progress(planner, stage="neural_repair", completed=stats["repair_calls"])
                    plan = ScheduleCandidate(name="neural-proposal", scenario=intent.scenario.clone(), goals=intent.goals.clone(),
                        blocks=[block.clone() for block in intent.blocks], provenance={"action_schema": "goal-order-1.0"},
                        actions=proposal["actions"], repaired_decisions=deepcopy(intent.decisions))
                    stats["solver_calls"] += 1
                    stats["repair_calls"] += 1
                    repaired = scheduler.repair(plan, DynamicConstraintFeedback(name="neural-proposal"))
                    if repaired.status == "FEASIBLE":
                        result = repaired
                        break
                if result is None:
                    result = fallback("0746_NO_VALIDATED_NEURAL_CANDIDATE")
    if prefix_context is not None:
        from planner.plugins.training.graph_transformer.inference.inference_context import (
            verify_prefix,
        )
        verify_prefix(result, prefix_context)
    if return_prediction:
        stats['final_prediction'] = None
        if not stats['fallback']['used'] and result.status == 'FEASIBLE':
            failure = None
            try:
                stats['final_prediction'] = value_prediction(bundle, intent, result, graph,
                    plugins=plugins, prefix_context=prefix_context)
            except PlannerError as error:
                if error.code not in ('0705_MODEL_INFERENCE_FAILED', '0712_MODEL_PREDICTION_INVALID'):
                    raise
                failure = error.code
            if failure:
                result = fallback(failure)
                if prefix_context is not None:
                    verify_prefix(result, prefix_context)
    stats["wall_s"] = time.monotonic() - started
    result.diagnostics = {**result.diagnostics, "learned": stats}
    return result
