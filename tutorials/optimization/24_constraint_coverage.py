"""Общие L2/L3: библиотека правила → снимок → отчёт полноты через MSB.

Запуск: python tutorials/optimization/24_constraint_coverage.py. Только метаданные, без
GDS/SOAP, каталогов, наблюдений и обучения. Новое правило ещё не проверено:
пример намеренно не создаёт фиктивного свидетельства допустимости.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ConstraintSpec, EngineProfile, MissionProject, ScenarioSnapshot


def main():
    """Подключение правила явно; библиотечная запись не меняет старый снимок."""
    project = MissionProject(name="constraint-coverage-tutorial")
    planner = MissionPlanner(project)
    rule = ConstraintSpec(name="positive-duration", kind="hard",
        expression={"kind": "formula", "source": "duration > 0"}, units={"duration": "s"},
        owner="Автор постановки", evidence_refs=["contract:positive-action-duration"])
    planner.configure(project, entity=rule.to_dict())
    scenario = ScenarioSnapshot(frame="ICRF", name="input", scenario="antennaarray",
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=10., time_quantum_s=1.,
        profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classical"), config={})
    original = planner.snapshot(project, scenario=scenario.to_dict())
    before = planner.constraint_coverage(project, object_name=original.name)
    scenario.config = {"constraints": [rule.to_dict()]}
    revised = planner.snapshot(project, scenario=scenario.to_dict())
    after = planner.constraint_coverage(project, object_name=revised.name)
    return {"original": before.to_dict(), "revised": after.to_dict()}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
