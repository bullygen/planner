"""Своя схема отчёта в блокноте: явные поля, единицы и обычный DataProduct.

Числа ниже — учебная сохранённая оценка, без запуска L2–L4. Схема принадлежит
этому примеру; библиотека не выбирает состав отчёта антенного эксперимента.
Для своего опыта измените поля SCHEMA и функцию report_from_evaluation.
"""

import json
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    DataProduct,
    EngineProfile,
    Goals,
    MissionProject,
    PlanEvaluation,
    ScenarioSnapshot,
    ScheduleCandidate,
    ScienceEvaluation,
)
from mission_planner.physics.units import convert_value

SCHEMA = {
    "type": "object",
    "required": ["execution_confirmed", "sigma_xp_rad", "sigma_yp_rad", "units"],
    "properties": {
        "execution_confirmed": {"type": "boolean"},
        "sigma_xp_rad": {"type": ["number", "null"], "minimum": 0},
        "sigma_yp_rad": {"type": ["number", "null"], "minimum": 0},
        "units": {"const": {"sigma_xp_rad": "rad", "sigma_yp_rad": "rad"}},
    },
    "additionalProperties": False,
}


def report_from_evaluation(planner, evaluation, *, name="my-eop-report"):
    """Выбранные пользователем оценки углов; неизвестное не становится нулём."""
    data = {
        "execution_confirmed": bool(evaluation.twin and evaluation.twin.success),
        "units": {"sigma_xp_rad": "rad", "sigma_yp_rad": "rad"},
    }
    for field in ("sigma_xp_rad", "sigma_yp_rad"):
        value = evaluation.science.metrics.get(field) if evaluation.science else None
        data[field] = (
            convert_value(value, evaluation.science.metric_units.get(field), "rad", field=field)
            if value is not None
            else None
        )
    product = DataProduct(
        name=name,
        format_id="my-eop-report-1.0",
        data_schema=SCHEMA,
        data=data,
        provenance={"evaluation_ref": evaluation.name, "evaluation_fingerprint": evaluation.fingerprint()},
    )
    return planner.configure(planner.project, entity=product.to_dict())


def example():
    scene = ScenarioSnapshot(
        name="saved-input",
        scenario="antennaarray",
        frame="ICRF",
        epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=60.0,
        time_quantum_s=1.0,
        profile=EngineProfile(name="user-models"),
        config={},
    )
    plan = ScheduleCandidate(name="saved-plan", scenario=scene, goals=Goals(name="goals"))
    science = ScienceEvaluation(
        name="saved-science",
        metrics={"sigma_xp_rad": 1e-7},
        metric_units={"sigma_xp_rad": "rad"},
        applicability=["Учебные числа, без физического расчёта"],
    )
    evaluation = PlanEvaluation(name="saved-evaluation", schedule=plan, feasible=False, science=science)
    project = MissionProject(name="my-report-project")
    project.add_item(evaluation)
    report = report_from_evaluation(MissionPlanner(project), evaluation)
    assert report.data["sigma_yp_rad"] is None and not report.data["execution_confirmed"]
    assert project.get_item(report.name).data_schema == SCHEMA
    return report


if __name__ == "__main__":
    print(json.dumps(example().to_dict(), ensure_ascii=False, indent=2, allow_nan=False))
