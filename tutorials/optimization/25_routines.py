"""Все сценарии: применение библиотеки процедур через Python/MSB.

Этот пример только формирует задачу, не запускает GDS, SOAP или получение ПВЗ.
Для исполнения нужна полная конфигурация физического сценария.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (EngineProfile, ExperimentIntent, Goals, MissionProject,
                                   RoutineDefinition, ScenarioSnapshot)


def main():
    """Создать именованный антенный scan, явно указывая модели и параметры."""
    project = MissionProject(name="routine-tutorial")
    # Здесь только идентификаторы станций: их координаты и механика требуются
    # уже физическому L2/L3. Этот tutorial не заявляет готовность к наблюдению.
    scenario = ScenarioSnapshot(frame="ICRF", name="inputs", scenario="antennaarray",
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=100., time_quantum_s=1.,
        profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classical"), config={"stations": [
            {"station_id": name} for name in ("station-a", "station-b", "station-c")]})
    intent = ExperimentIntent(name="task", scenario=scenario, goals=Goals(name="goals"))
    project.add_item(intent)
    procedure = RoutineDefinition(name="eop-scan-25s", compiler_id="antenna_scan",
        scenarios=["antennaarray"], kind="science_scan", simulator_action="antenna_track", science_hook="eop",
        nominal_duration_model="explicit_duration_s", resource_effect_model="station_occupancy",
        state_effect_model="antenna_drive_v3", effects={"resources": ["station-a", "station-b", "station-c"]},
        parameters_schema={"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
            "properties": {"duration_s": {"type": "number", "minimum": 20, "maximum": 30}},
            "required": ["duration_s"], "additionalProperties": False})
    planner = MissionPlanner(project)
    planner.configure(project, entity=procedure.to_dict())
    result = planner.instantiate_routine(project.get_item("task"), routine_name=procedure.name,
        goal_name="scan-1", target_id="catalogue-source", parameters={"duration_s": 25.},
        windows=[{"name": "window", "start_s": 60., "end_s": 100.}])
    assert not project.get_item("task").goals.get_items()
    return {"intent": result.name, "scenario": result.scenario.name,
            "goal": result.goals.get("scan-1").to_dict(), "computed": False}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
