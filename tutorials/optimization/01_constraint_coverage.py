"""Сравните снимки сценария до и после добавления правила L2 и L3.

Выполните python tutorials/optimization/01_constraint_coverage.py.
MSB проверяет наличие правила в снимке. Для проверки его выполнения
потребуется отдельный расчёт. Пример работает только с метаданными.
"""

import json

from planner import MissionPlanner
from planner.domain import ConstraintSpec, EngineProfile, MissionProject, ModelSnapshot


def main():
    """Подключение правила явно; библиотечная запись не меняет старый снимок."""
    project = MissionProject(name="constraint-coverage-tutorial")
    planner = MissionPlanner(project)
    rule = ConstraintSpec(name="positive-duration", kind="hard",
        expression={"kind": "formula", "source": "duration > 0"}, units={"duration": "s"},
        owner="Автор постановки", evidence_refs=["contract:positive-action-duration"])
    planner.configure(project, entity=rule.to_dict())
    snapshot = ModelSnapshot(frame="ICRF", name="input", domain="antennaarray",
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=10., time_quantum_s=1.,
        profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classical"), config={})
    original = planner.configure(project, entity=snapshot.to_dict())
    before = planner.constraint_coverage(project, object_name=original.name)
    snapshot.config = {"constraints": [rule.to_dict()]}
    snapshot.name = 'revised'
    revised = planner.configure(project, entity=snapshot.to_dict())
    after = planner.constraint_coverage(project, object_name=revised.name)
    return {"original": before.to_dict(), "revised": after.to_dict()}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
