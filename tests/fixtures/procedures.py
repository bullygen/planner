"""Исходные планы для проверки процедур и действия ограничений."""

from types import SimpleNamespace

from planner.domain import (ConstraintSpec, EngineProfile, ExperimentIntent, Goals,
    MissionProject, RoutineDefinition, ScenarioSnapshot, ScheduleCandidate, TimeWindow)
from planner.domain.plans import schedule_hash
from planner.runtime.engines.routines import default_routine_registry


SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
    "properties": {"duration_s": {"type": "number", "exclusiveMinimum": 0},
                   "action_parameters": {"type": "object"}, "resources": {"type": "array", "items": {"type": "string"}}},
    "required": ["duration_s"], "additionalProperties": False}


def routine_input(scenario="antennaarray"):
    """Никакой генерации каталога, эфемерид или SOAP sandbox."""
    antenna = scenario == "antennaarray"
    profile = EngineProfile(name="profile", twin="antenna" if antenna else "soap",
        observation="eop" if antenna else "single_dish", science="fisher" if antenna else "single_dish_completion")
    snapshot = ScenarioSnapshot(frame="ICRF", name="snapshot", scenario=scenario, epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=profile, config={"sources": [
            {"source_id": "target", "ra_rad": 0., "dec_rad": 0., "frame": "ICRF"}],
            "stations": [{"station_id": "station", "initial_state": {"az_deg": 0., "el_deg": 30.}}],
            "scan_duration_range_s": [1., 10.]})
    intent = ExperimentIntent(name="intent", scenario=snapshot, goals=Goals(name="goals"))
    routine = RoutineDefinition(name="routine", kind="science_scan" if antenna else "engineering_hold",
        compiler_id="antenna_scan" if antenna else "soap_action", scenarios=[scenario], parameters_schema=SCHEMA,
        nominal_duration_model="explicit_duration_s", resource_effect_model="station_occupancy" if antenna else "spacecraft_resources",
        state_effect_model="antenna_drive_v3" if antenna else "soap_attitude",
        simulator_action="antenna_track" if antenna else "stop", science_hook="eop" if antenna else None,
        effects={"resources": ["station" if antenna else "spacecraft"]})
    engines = SimpleNamespace(resolve=lambda kind, context: SimpleNamespace(spec=SimpleNamespace(
        plugin_id=getattr(context.profile, kind), capabilities={"routine_conditions": True})))
    return intent, routine, engines


def instantiate(intent, definition, engines, *, constraints=None, parameters=None):
    """Штатный factory интерфейс без диспетчера и внешних исполнений."""
    return default_routine_registry().instantiate(definition, intent, name="created", target_id="target",
        windows=[TimeWindow(name="window", start_s=0., end_s=10.).to_dict()], priority=1., optional=False,
        parameters={"duration_s": 2.} if parameters is None else parameters,
        constraints=constraints or {}, engines=engines)


def coverage_input():
    """Пустые метаданные; выставленный fixture check_level не запускает twin."""
    rule = ConstraintSpec(name="duration-rule", kind="hard", expression={"kind": "formula", "source": "duration > 0"},
                          owner="engineer", evidence_refs=["requirement:duration"], approval_state="released")
    scenario = ScenarioSnapshot(frame="ICRF", name="original", scenario="antennaarray", epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="profile"),
        config={"constraints": [rule.to_dict()]})
    project = MissionProject(name="coverage")
    project.add_item(scenario)
    plan = ScheduleCandidate(name="plan", scenario=scenario.clone(), goals=Goals(name="goals"),
                             status="FEASIBLE", diagnostics={"check_level": "dynamics"})
    plan.checked_hash = schedule_hash(plan)
    return project, scenario, rule, plan
