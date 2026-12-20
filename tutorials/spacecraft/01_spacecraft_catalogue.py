"""Single Dish: контракт каталога, GDS, native SOAP, раздельные L4 метрики.

Запуск: python tutorials/spacecraft/01_spacecraft_catalogue.py. Нужна установленная по
external/dependency_manifests/sources.lock.json сборка SOAP. Одна 20-min экспозиция, синтетический прибор,
без годовой программы; SNR/точность источника остаются неизвестными.
"""

from planner.domain.simulation import native_result_view
import json
from planner.domain.plans import require_checked
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.science.spacecraft.catalogue_inputs import goals_from_catalogue
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def main():
    intent = build_spacecraft_input(exposure_s=1200.0, scan_count=1)
    source = intent.snapshot.config["sources"][0]
    source.update(
        mode="point",
        duration_range_s=[1200.0, 3600.0],
        scientific_value=2.0,
        priority=1.0,
        urgency=0.25,
        low_priority_too=False,
    )
    contract = {
        "required_exposure_s": 1200.0,
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-sd-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["sd-receiver"],
            "additional_power_w": 20.0,
            "bands": [],
            "recording_streams": [],
        },
    }
    goals = goals_from_catalogue(
        [source],
        intent.snapshot.horizon_s,
        contracts={source["source_id"]: contract},
        orientation={"telescope_axis_body": [1.0, 0.0, 0.0], "reference_axis_body": [0.0, 0.0, 1.0]},
        time_quantum_s=intent.snapshot.time_quantum_s,
        optional=False,
    )
    goals.get_items()[0].windows = [w.clone() for w in intent.goals.get_items()[0].windows]
    intent.goals = goals
    plan = GdsScheduler().plan(intent)
    require_checked(plan)
    twin = SoapTwin().simulate_nominal(plan)
    science = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    return {
        "status": plan.status,
        "twin_success": twin.success,
        "metrics": science.metrics,
        "final_angular_velocity_body_rad_s": twin.final_state["angular_velocity_body_rad_s"],
        "soap_result": native_result_view(twin.provenance["soap_result"]),
        "science_fidelity": science.fidelity,
    }


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
