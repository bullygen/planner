"""Антенная сеть: отказ станции, F2–F4, инженерные запасы и интервалы.

Запуск: python tutorials/antenna/03_uncertainty.py. Вероятность .01 вымышлена только
для демонстрации стратификации; она не характеризует реальные станции.
При шести реализациях на stratum нельзя подтвердить надёжность .999.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    project = MissionProject(name="uncertainty-tutorial")
    intent = demo_intent(scan_count=2)
    project.add_item(intent)
    planner = MissionPlanner(project)
    evaluation = planner.evaluate(intent)
    result = planner.assess(evaluation.schedule, configuration={
        "seed": 53,
        "fault_strata": [
            {"name": "nominal", "probability": .99, "changes": []},
            {"name": "station_outage", "probability": .01,
             "changes": [{"path": ["stations", 0, "available"], "value": False}]},
        ],
        "margins": [{"name": "elevation", "field": "elevation_margin_deg", "unit": "deg", "lower": 0.}],
    }, fidelity_policy={
        "stages": [{"tier": "F2", "samples_per_stratum": 2},
                   {"tier": "F3", "samples_per_stratum": 4},
                   {"tier": "F4", "samples_per_stratum": 6}],
        "confidence": .95, "minimum_tier": "F4", "success_probability_threshold": .999,
    })
    keys = ("fidelity", "n_runs", "success_probability", "success_interval", "decision", "confidence",
            "failure_mode_counts", "cvar_exposure_loss", "margin_quantiles", "fidelity_history")
    return {key: result.summary[key] for key in keys}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
