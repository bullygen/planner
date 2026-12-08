"""Антенная сеть: явные ScanIntent и воспроизводимые предложения для L1/L2.

Предложение источника не удостоверяет видимость, slew или научную ценность.
Эти проверки выполняют штатные GDS, антенный twin и EOP inference.
"""

import math
from copy import deepcopy

import numpy as np

from planner.domain import Goals, ObservationGoal, TimeWindow
from planner.errors import PlannerError
from planner.physics.antenna.antenna_network import minimum_stations
from planner.storage.local_project_store import digest


def propose_scan_intents(scenario, *, source_ids, station_ids, start_s, end_s, cadence_s,
                         duration_s, flexibility_s=None, seed, max_candidates=2000):
    """Равномерные независимые предложения из явного пула, без ранжирования науки.

    cadence задаёт плотность намерений, а не гарантированный темп исполнения.
    Число и распределение предложений воспроизводимы; max_candidates — бюджет.
    Полученные цели optional: target observations является целью, не hard quota.
    """
    numbers = (start_s, end_s, cadence_s, duration_s)
    if flexibility_s is not None:
        numbers += (flexibility_s,)
    if (not isinstance(source_ids, list) or not source_ids
            or any(not isinstance(s, str) or not s for s in source_ids) or len(set(source_ids)) != len(source_ids)
            or not isinstance(station_ids, list) or any(not isinstance(s, str) or not s for s in station_ids)
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in numbers)
            or not 0 <= start_s < end_s <= scenario.horizon_s or cadence_s <= 0 or duration_s <= 0
            or flexibility_s is not None and flexibility_s < 0
            or type(seed) is not int or not 0 <= seed < 2**64 or type(max_candidates) is not int or max_candidates < 1):
        raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Нужны пул источников, конечные окна/шаги, seed и бюджет")
    count = max(0, math.floor((end_s - start_s - duration_s) / cadence_s + 1e-10) + 1)
    if not 1 <= count <= max_candidates:
        raise PlannerError("ANTENNA_CANDIDATE_BUDGET", "Число предложений вне бюджета", candidates=count)
    rng = np.random.default_rng(seed)
    return [{"candidate_id": f"candidate-{index:05d}", "source_id": str(rng.choice(source_ids)),
             "station_ids": list(station_ids), "duration_s": duration_s, "optional": True,
             **({"preferred_start_s": start_s + index * cadence_s, "flexibility_s": flexibility_s}
                if flexibility_s is not None else {})}
            for index in range(count)]


def candidate_intent(template, catalogue, requests, *, proposal=None):
    """Новая задача с ограниченным списком кандидатов; данные станций берутся из шаблона.

    Требуются реальные параметры/начальные состояния для рабочего сценария.
    Старые свободные цели заменяются новой версией; fixed blocks добавляют после
    генерации. Здесь нельзя автоматически переносить прежние сертификаты.
    """
    from planner.plugins.science.data_products import require_product, ICRF3

    catalogue = require_product(catalogue, ICRF3)
    if template.scenario.scenario != "antennaarray":
        raise PlannerError("ANTENNA_SCENARIO_INVALID", "Нужны антенный шаблон и каталог ICRF3")
    if template.blocks:
        raise PlannerError("ANTENNA_FIXED_BLOCKS", "Сначала подготовьте кандидатов, затем вставьте фиксированные блоки")
    if not isinstance(requests, list) or not requests:
        raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Задайте непустой список scan_intents")
    sources = {s["source_id"]: s for s in catalogue.data["sources"]}
    station_ids = {s["station_id"] for s in template.scenario.config["stations"]}
    config = deepcopy(template.scenario.config)
    minimum = minimum_stations(config)
    low, high = config["scan_duration_range_s"]
    quantum, horizon = template.scenario.time_quantum_s, template.scenario.horizon_s
    goals, preferred, seen = Goals(name="antenna-candidates"), {}, set()
    catalogue_hash = digest(catalogue.to_dict())
    try:
        for request in requests:
            name, source, participants = (request[k] for k in ("candidate_id", "source_id", "station_ids"))
            duration = request["duration_s"]
            priority, optional = request.get("priority", 1.), request.get("optional", True)
            if (not isinstance(name, str) or not name or name in seen or source not in sources
                    or not sources[source].get("enabled", True) or not isinstance(participants, list)
                    or len(set(participants)) != len(participants) or len(participants) < minimum
                    or set(participants) - station_ids or type(optional) is not bool
                    or any(type(x) not in (int, float) or not math.isfinite(x) for x in (duration, priority))
                    or not low <= duration <= min(high, horizon) or priority < 0
                    or abs(duration / quantum - round(duration / quantum)) > 1e-8):
                raise ValueError("source/station/window/grid")
            windows = []
            if "preferred_start_s" in request or "flexibility_s" in request:
                start, flexibility = request["preferred_start_s"], request["flexibility_s"]
                if (any(type(x) not in (int, float) or not math.isfinite(x) for x in (start, flexibility))
                        or flexibility < 0 or not 0 <= start <= horizon - duration
                        or any(abs(x / quantum - round(x / quantum)) > 1e-8 for x in (start, flexibility))):
                    raise ValueError("candidate window/grid")
                windows.append(TimeWindow(name="candidate-window", start_s=max(0., start - flexibility),
                                          end_s=min(horizon, start + duration + flexibility)))
                preferred[name] = start
            seen.add(name)
            goals.add(ObservationGoal(name=name, target_id=source, kind="science_scan", resources=list(participants),
                duration_s=duration, priority=priority, optional=optional,
                windows=windows,
                provenance={"candidate": deepcopy(request), "catalogue_hash": catalogue_hash}))
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Проверьте ID источников/станций, длительности и сетку кандидатов", detail=str(error)) from error
    result = template.clone()
    result.goals, result.initial_schedule = goals, None
    result.decisions = {"preferred_starts_s": preferred} if preferred else {}
    config["sources"] = deepcopy(catalogue.data["sources"])
    if config.get("locked_actions") or config.get("past_until_s", 0):
        raise PlannerError("ANTENNA_FIXED_BLOCKS", "Генерация требует шаблон без зафиксированного прошлого")
    for constraint in config.get("constraints", []):
        expression = constraint.get("expression", {})
        if expression.get("kind") == "precedence" and any(expression.get(key) not in seen for key in ("before", "after")):
            raise PlannerError("ANTENNA_CONSTRAINT_TARGET_INVALID", "Ограничение шаблона ссылается на цель вне нового списка кандидатов")
    result.scenario.config = config
    result.provenance = deepcopy(template.provenance) | {
        "parent_hash": digest(template.to_dict()), "source_catalogue_name": catalogue.name,
        "source_catalogue_hash": catalogue_hash, "candidate_proposal": deepcopy(proposal),
        "candidate_count": len(requests), "physical_execution_confirmed": False,
    }
    result.name = "antenna-candidates-" + digest(result.to_dict())[:20]
    return result


def apply_candidate_choice(intent, spec, value):
    """L1 меняет источник/состав сети; GDS и L3 заново проверяют кинематику и число станций."""
    if intent.scenario.scenario != "antennaarray" or spec.get("type") != "int":
        raise PlannerError("DECISION_INVALID", "source/station choice требует антенный сценарий и type=int")
    choices = spec.get("choices")
    if not isinstance(choices, list) or type(value) is not int or not 0 <= value < len(choices):
        raise PlannerError("DECISION_INVALID", "Значение отсутствует в choices")
    goal = intent.goals.get(spec["goal_id"])
    if goal.kind != "science_scan":
        raise PlannerError("DECISION_INVALID", "Выбор источника/станций применим к science_scan")
    choice = choices[value]
    if spec["kind"] == "source_choice":
        if choice not in {s["source_id"] for s in intent.scenario.config["sources"]}:
            raise PlannerError("DECISION_INVALID", "Источник choices отсутствует в каталоге")
        goal.target_id = choice
    else:
        config = intent.scenario.config
        minimum = minimum_stations(config)
        if (not isinstance(choice, list) or any(not isinstance(s, str) for s in choice)
                or len(set(choice)) != len(choice) or len(choice) < minimum
                or set(choice) - {s["station_id"] for s in config["stations"]}):
            raise PlannerError("DECISION_INVALID", "В choices нужны уникальные существующие станции и достаточное их число")
        goal.resources = list(choice)
