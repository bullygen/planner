"""Single Dish: контракт каталога → GDS → native SOAP → раздельные L4 метрики.

Запуск: python tutorials/spacecraft/05_spacecraft_catalogue.py. Нужна установленная по
external/dependency_manifests/sources.lock.json сборка SOAP. Одна 20-min экспозиция, синтетический прибор,
без годовой программы; SNR/точность источника остаются неизвестными.
"""

import json

from mission_planner.domain.plans import require_checked
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft import goals_from_catalogue


def main():
    intent = demo_intent(exposure_s=1200., scan_count=1)
    # Геометрия этого источника выбрана demo_intent по ограничениям Sun/Earth/Moon.
    # Контракт каталога компилируется тем же путём, что пользовательские источники.
    source = intent.scenario.config["sources"][0]
    source.update(mode="point", duration_range_s=[1200., 3600.], scientific_value=2., priority=1.,
                  urgency=.25, low_priority_too=False)
    contract = {"required_exposure_s": 1200., "roll_rad": 0., "pointing_tolerance_rad": 1e-4,
                "partial_science_allowed": False,
                "instrument": {"name": "synthetic-sd-receiver", "provenance": {"synthetic": True},
                               "exclusive_resources": ["sd-receiver"], "additional_power_w": 20.,
                               "bands": [], "recording_streams": []}}
    goals = goals_from_catalogue([source], intent.scenario.horizon_s, contracts={source["source_id"]: contract},
        orientation={"telescope_axis_body": [1., 0., 0.], "reference_axis_body": [0., 0., 1.]},
        time_quantum_s=intent.scenario.time_quantum_s, optional=False)
    # Окно удержания из fixture избегает подмены выбора миссионных окон учебным примером.
    goals.get_items()[0].windows = [w.clone() for w in intent.goals.get_items()[0].windows]
    intent.goals = goals
    plan = GdsScheduler().plan(intent)
    require_checked(plan)
    twin = SoapTwin().simulate_nominal(plan)
    science = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    return {"status": plan.status, "twin_success": twin.success, "metrics": science.metrics,
            "final_angular_velocity_body_rad_s": twin.final_state["angular_velocity_body_rad_s"],
            "soap_result": twin.provenance["soap_result"], "science_fidelity": science.fidelity}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
