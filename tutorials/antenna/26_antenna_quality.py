"""Antennaarray: отдельные цели участия/покрытия и новая версия задачи MSB.

Пример только настраивает synthetic intent. Не запускает GDS, L3/L4, обучение
или загрузку каталога. Серверный evaluate выполняется пользователем отдельно.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    """Сохранить неизменяемый исходник, явно указав независимые статистические цели."""
    project = MissionProject(name="antenna-quality-tutorial")
    original = demo_intent(scan_count=2)
    project.add_item(original)
    planner = MissionPlanner(project)
    configured = original.clone()
    configured.name = "antenna-with-coverage"
    configured.scenario.config["science"]["sky_coverage"] = {"nside": 8, "window_s": 120.}
    # Сохраняем исходные science/geometry цели, добавляя отдельные компоненты.
    configured.scenario.config["objectives"] += [
        {"name": "participation", "source": "science", "metric": "station_scan_count_std", "direction": "min", "unit": "1"},
        {"name": "sky", "source": "science", "metric": "celestial_direction_entropy", "direction": "max", "unit": "1"},
        {"name": "local_sky", "source": "science", "metric": "min_window_station_occupied_fraction", "direction": "max", "unit": "%"},
    ]
    result = planner.configure(project, entity=configured.to_dict())
    assert "sky_coverage" not in original.scenario.config["science"]
    return {"intent": result.name, "sky_coverage": result.scenario.config["science"]["sky_coverage"],
            "objectives": result.scenario.config["objectives"], "computed": False}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
