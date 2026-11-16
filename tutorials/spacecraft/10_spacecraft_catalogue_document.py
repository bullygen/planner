"""Spacecraft §§2–3/31: сохранить и выгрузить 20 синтетических источников.

Не запускает GDS/SOAP, не строит миссию и не обращается к сети.
"""

from collections import Counter

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import GenerateScienceCatalogue
from mission_planner.plugins.science.spacecraft.spacecraft_catalogue import ExportScienceCatalogue


def main():
    """Два шага используют ту же операцию MSB, что любой другой прибор."""
    project = MissionProject(name="catalogue-example")
    scene = ScenarioSnapshot(
        name="catalogue-context",
        scenario="spacecraft",
        epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=7200.0,
        time_quantum_s=60.0,
        profile=EngineProfile(name="not-used"),
    )
    intent = ExperimentIntent(name="input", scenario=scene, goals=Goals(name="empty"), seed=42)
    project.add_item(intent)
    plugin = ApplicationPlugin(
        name="catalogue-only", tasks=(GenerateScienceCatalogue, ExportScienceCatalogue)
    )
    planner = MissionPlanner(project, plugins=(plugin,))
    product = planner.run_task(intent, task="generate_science_catalogue", count=20)
    document = planner.run_task(product, task="export_science_catalogue")
    return {
        "format": document["schema_version"],
        "seed": document["seed"],
        "sources": len(document["sources"]),
        "modes": dict(Counter(row["program"] for row in document["sources"])),
        "simulation_calls": 0,
    }


if __name__ == "__main__":
    print(main())
