"""Spacecraft: native scan 3660 s и две цели с автоматическим переходом SOAP.

python tutorials/spacecraft/02_spacecraft_scan_and_slew.py [--output receipt.json]
Нужна сборка SOAP из external/dependency_manifests/sources.lock.json. Все аппаратные данные — sandbox;
проверка не является приёмкой реального КА или научной чувствительности.
"""

from planner.errors import error_code
from planner.domain.simulation import native_result_view
import argparse
import json
import math
from pathlib import Path
from scipy.spatial.transform import Rotation
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.science.spacecraft.catalogue_inputs import goals_from_catalogue
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
class RecordedNativeTwin:
    """Записывает результаты реального L3; не заменяет физическую модель."""

    def __init__(self):
        self.twin, self.probes = (SoapTwin(), [])

    def simulate_nominal(self, schedule, seed=42):
        result = self.twin.simulate_nominal(schedule, seed)
        self.probes.append(
            {
                "success": result.success,
                "run_id": native_result_view(result.provenance["soap_result"])["run_id"],
                "horizon_s": schedule.snapshot.horizon_s,
                "violations": [v.code for v in result.feedback.violations],
                "actions": [
                    {"kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s}
                    for a in schedule.actions
                ],
            }
        )
        return result


def scan_intent():
    """Заданный путь q0·Exp(omega*t); ошибку на всём интервале измеряет L3."""
    intent = build_spacecraft_input(exposure_s=3660.0, scan_count=1)
    source = intent.snapshot.config["sources"][0]
    source.update(
        mode="scan_spacecraft",
        duration_range_s=[3601.0, 7200.0],
        scientific_value=1.0,
        priority=1.0,
        urgency=0.0,
        low_priority_too=False,
    )
    initial = Rotation.from_quat(
        intent.goals.get_items()[0].parameters["target_quaternion_wxyz"], scalar_first=True
    )
    final = initial * Rotation.from_rotvec([0.0, 0.0, 0.001])
    contract = {
        "required_exposure_s": 3660.0,
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "velocity_rad_s": [0.0, 0.0, 0.001 / 3660.0],
        "max_angular_rate_rad_s": [0.0001] * 3,
        "attitude_trajectory": {
            "offset_s": [0.0, 3660.0],
            "quaternion_wxyz": [
                initial.as_quat(scalar_first=True).tolist(),
                final.as_quat(scalar_first=True).tolist(),
            ],
        },
        "instrument": {
            "name": "synthetic-scanner",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["sd-receiver"],
            "additional_power_w": 20.0,
            "bands": [],
            "recording_streams": [],
        },
    }
    intent.goals = goals_from_catalogue(
        [source],
        intent.snapshot.horizon_s,
        contracts={source["source_id"]: contract},
        orientation={"telescope_axis_body": [1.0, 0.0, 0.0], "reference_axis_body": [0.0, 0.0, 1.0]},
        time_quantum_s=1.0,
        optional=False,
    )
    return intent


def two_directions_intent():
    """Короткие экспозиции проверяют переход и отказы probe, не науку Single Dish."""
    intent = build_spacecraft_input(exposure_s=3.0, scan_count=2)
    intent.snapshot.horizon_s = 150.0
    intent.snapshot.config["resources"] = resource_inputs(150.0)
    first, second = intent.goals.get_items()
    target = Rotation.from_quat(
        first.parameters["target_quaternion_wxyz"], scalar_first=True
    ) * Rotation.from_rotvec([0.0, 0.0, 0.01])
    direction = target.apply([1.0, 0.0, 0.0])
    source = dict(
        intent.snapshot.config["sources"][0],
        source_id="second-direction",
        ra_rad=math.atan2(direction[1], direction[0]) % (2 * math.pi),
        dec_rad=math.asin(direction[2]),
    )
    intent.snapshot.config["sources"].append(source)
    second.target_id = source["source_id"]
    second.parameters["target_quaternion_wxyz"] = target.as_quat(scalar_first=True).tolist()
    return intent


def main():
    receipts = {}
    for name, intent in (("scan_3660s", scan_intent()), ("automatic_slew", two_directions_intent())):
        twin = RecordedNativeTwin()
        plan = GdsScheduler(twin=twin).plan(intent)
        if plan.status != "FEASIBLE":
            details = {"case": name, "status": plan.status, "violations": [v.to_dict() for v in plan.violations]}
            raise RuntimeError(f"{error_code('EXAMPLE_INFEASIBLE')}: {details}")
        result = twin.simulate_nominal(plan)
        if not result.success:
            raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: SOAP не подтвердил итоговое исполнение")
        science = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(result))
        receipts[name] = {
            "plan": plan.to_dict(),
            "probes": twin.probes,
            "science": science.to_dict(),
            "installation": twin.twin.simulator.status()["active"],
        }
    return receipts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = main()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                name: {
                    "status": row["plan"]["status"],
                    "native_probes": len(row["probes"]),
                    "rejected_probes": sum((not p["success"] for p in row["probes"])),
                    "science_metrics": row["science"]["metrics"],
                }
                for name, row in result.items()
            },
            ensure_ascii=False,
            indent=2,
        )
    )
