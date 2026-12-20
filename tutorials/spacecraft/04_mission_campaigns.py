"""Spacecraft: назначение 1000 целей на год и native уточнение двух коротких окон.

python tutorials/spacecraft/04_mission_campaigns.py --mode all --output build/certification/campaigns.json
Годовой пример проверяет только assignment: окна и экспозиции синтетические,
физические контракты нужно заполнить. Native часть использует учебный SOAP
payload и две экспозиции по 1200 s с шагами GDS 1 s и 60 s.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from planner import MissionPlanner
from planner.domain import Goals, MissionProject, ObservationGoal
from planner.domain.plans import require_checked
from planner.plugins.science.spacecraft.catalogue_inputs import generate_catalogue
from planner.plugins.scheduler.spacecraft.spacecraft_campaigns import campaign_windows
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def year_program():
    """Учебный годовой каталог и три зарезервированных сеанса РСДБ."""
    intent = build_spacecraft_input()
    day = 86400.0
    intent.name = "year-program"
    intent.snapshot.horizon_s, intent.snapshot.time_quantum_s = (365 * day, 60.0)
    sources = generate_catalogue(
        count=1000,
        modes=["point"] * 800 + ["scan_bkna"] * 100 + ["scan_spacecraft"] * 50 + ["spectral_survey"] * 50,
    )
    intent.snapshot.config["sources"] = sources
    sessions = [
        {
            "window_id": f"external-vlbi-{i}",
            "mission_year": 1,
            "start_s": d * day,
            "end_s": (d + 1) * day,
            "locked": True,
            "provenance": {"synthetic_calendar_example": True},
        }
        for i, d in enumerate((100, 200, 300))
    ]
    intent.snapshot.config["reserved_windows"] = sessions
    survey = [s["source_id"] for s in sources if s["mode"] == "spectral_survey"]
    groups = [
        {"group_id": f"survey-{i}", "goal_ids": survey[i * 25 : (i + 1) * 25], "minimum_span_s": 14400.0}
        for i in range(2)
    ]
    intent.goals = Goals(name="year-goals")
    for source in sources:
        duration = (
            1200.0 if source["mode"] == "point" else 600.0 if source["mode"] == "spectral_survey" else 3660.0
        )
        intent.goals.add(
            ObservationGoal(
                name=source["source_id"],
                target_id=source["source_id"],
                kind=source["mode"],
                duration_s=duration,
                resources=["spacecraft"],
                priority=source["priority"],
                optional=source["low_priority_too"],
                parameters={
                    "scientific_value": source["scientific_value"],
                    "urgency": source["urgency"],
                    "physical_contract_pending": True,
                    "low_priority_too": source["low_priority_too"],
                },
            )
        )
    intent.provenance = {
        "synthetic": True,
        "scope": "calendar_assignment_only",
        "visibility_confirmed": False,
    }
    windows = campaign_windows(
        [
            {
                "campaign_id": "cold",
                "mission_year": 1,
                "start_s": 0.0,
                "end_s": 365 * day,
                "allowed_modes": ["point", "scan_bkna", "scan_spacecraft", "spectral_survey"],
            }
        ],
        fixed_sessions=sessions,
    )
    return (intent, windows, groups)


def native_program():
    """Две экспозиции по 1200 с планируются на двух сетках одной эпохи."""
    intent = build_spacecraft_input(exposure_s=1200.0, scan_count=2)
    intent.snapshot.profile.observation = "single_dish"
    intent.snapshot.profile.science = "single_dish_completion"
    intent.name = "native-campaign-program"
    intent.snapshot.horizon_s = 2520.0
    intent.snapshot.config["resources"] = resource_inputs(2520.0)
    windows = [
        {
            "window_id": name,
            "campaign_id": name,
            "mission_year": 1,
            "start_s": a,
            "end_s": b,
            "quantum_s": q,
            "allowed_modes": ["point"],
        }
        for name, a, b, q in (("fine", 0.0, 1260.0, 1.0), ("coarse", 1260.0, 2520.0, 60.0))
    ]
    return (intent, windows)


def main(mode, output, project_output=None):
    project = MissionProject(name="campaign-tutorial")
    planner = MissionPlanner(project)
    receipt = {}
    if mode in ("all", "calendar"):
        intent, windows, groups = year_program()
        project.add_item(intent)
        allocation = planner.run_task(
            intent, windows=windows, groups=groups, objective="scientific_value", task="allocate_mission"
        )
        assert allocation.status == "ALLOCATED" and allocation.summary["assigned_goal_count"] == 1000
        receipt["year_assignment"] = allocation.summary | {
            "status": allocation.status,
            "window_count": len(windows),
            "name": allocation.name,
        }
    if mode in ("all", "native"):
        intent, windows = native_program()
        project.add_item(intent)
        allocation = planner.run_task(intent, windows=windows, task="allocate_mission")
        first = planner.run_task(allocation, task="refine_mission")
        require_checked(first.schedule)
        second = planner.run_task(first, task="refine_mission")
        require_checked(second.schedule)
        assert second.status == "REFINED" and second.schedule.actions[0].start_s == first.schedule.actions[0].start_s
        execution = planner.simulate(second.schedule)
        science = planner.infer(planner.synthesize(execution))
        assert execution.success
        receipt["native_windows"] = {
            "status": second.status,
            "history": second.history,
            "epoch_preserved": first.schedule.snapshot.epoch_utc == second.schedule.snapshot.epoch_utc,
            "base_quantum_s": second.schedule.snapshot.time_quantum_s,
            "fine_grid_cells": first.schedule.diagnostics["gds_grid_cells"],
            "coarse_grid_cells": second.schedule.diagnostics["gds_grid_cells"],
            "actions": [
                {"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s, "locked": a.locked}
                for a in second.schedule.actions
            ],
            "twin_success": execution.success,
            "science_metrics": science.metrics,
            "soap_result": native_result_view(execution.provenance["soap_result"]),
            "name": second.name,
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    if project_output:
        project_output.parent.mkdir(parents=True, exist_ok=True)
        project_output.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(
        json.dumps(
            {
                "output": str(output),
                "year_status": receipt.get("year_assignment", {}).get("status"),
                "native_status": receipt.get("native_windows", {}).get("status"),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("all", "calendar", "native"), default="all")
    parser.add_argument("--output", type=Path, default=Path("build/certification/campaigns.json"))
    parser.add_argument("--project-output", type=Path)
    args = parser.parse_args()
    main(args.mode, args.output, args.project_output)
