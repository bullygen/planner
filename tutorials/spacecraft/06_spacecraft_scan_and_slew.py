"""Spacecraft: native scan 3660 s и две цели с автоматическим переходом SOAP.

python tutorials/spacecraft/06_spacecraft_scan_and_slew.py [--output receipt.json]
Нужна сборка SOAP из external/dependency_manifests/sources.lock.json. Все аппаратные данные — sandbox;
проверка не является приёмкой реального КА или научной чувствительности.
"""

import argparse
import json
import math
from pathlib import Path

from scipy.spatial.transform import Rotation

from mission_planner.domain import TimeWindow
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft import goals_from_catalogue
from mission_planner.scenarios.svlbi import demo_resources


class RecordedNativeTwin:
    """Записывает результаты реального L3; не заменяет физическую модель."""

    def __init__(self):
        self.twin, self.probes = SoapTwin(), []

    def simulate_nominal(self, schedule, seed=42):
        result = self.twin.simulate_nominal(schedule, seed)
        self.probes.append({"success": result.success, "run_id": result.provenance["soap_result"]["run_id"],
            "horizon_s": schedule.scenario.horizon_s, "violations": [v.code for v in result.feedback.violations],
            "actions": [{"kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s} for a in schedule.actions]})
        return result


def scan_intent():
    """Заданный путь q0·Exp(omega*t); ошибку на всём интервале измеряет L3."""
    intent = demo_intent(exposure_s=3660., scan_count=1)
    source = intent.scenario.config["sources"][0]
    source.update(mode="scan_spacecraft", duration_range_s=[3601., 7200.], scientific_value=1.,
                  priority=1., urgency=0., low_priority_too=False)
    initial = Rotation.from_quat(intent.goals.get_items()[0].parameters["target_quaternion_wxyz"], scalar_first=True)
    final = initial * Rotation.from_rotvec([0., 0., .001])
    contract = {"required_exposure_s": 3660., "roll_rad": 0., "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False, "velocity_rad_s": [0., 0., .001 / 3660.],
        "max_angular_rate_rad_s": [1e-4] * 3,
        "attitude_trajectory": {"offset_s": [0., 3660.],
            "quaternion_wxyz": [initial.as_quat(scalar_first=True).tolist(), final.as_quat(scalar_first=True).tolist()]},
        "instrument": {"name": "synthetic-scanner", "provenance": {"synthetic": True},
                       "exclusive_resources": ["sd-receiver"], "additional_power_w": 20.,
                       "bands": [], "recording_streams": []}}
    intent.goals = goals_from_catalogue([source], intent.scenario.horizon_s, contracts={source["source_id"]: contract},
        orientation={"telescope_axis_body": [1., 0., 0.], "reference_axis_body": [0., 0., 1.]},
        time_quantum_s=1., optional=False)
    intent.goals.get_items()[0].windows = [TimeWindow(name="scan", start_s=0., end_s=3660.)]
    return intent


def two_directions_intent():
    """Короткие экспозиции проверяют переход и отказы probe, не науку Single Dish."""
    intent = demo_intent(exposure_s=3., scan_count=2)
    intent.scenario.horizon_s = 150.
    intent.scenario.config["resources"] = demo_resources(150.)
    first, second = intent.goals.get_items()
    target = Rotation.from_quat(first.parameters["target_quaternion_wxyz"], scalar_first=True) * Rotation.from_rotvec([0., 0., .01])
    direction = target.apply([1., 0., 0.])
    source = dict(intent.scenario.config["sources"][0], source_id="second-direction",
                  ra_rad=math.atan2(direction[1], direction[0]) % (2 * math.pi), dec_rad=math.asin(direction[2]))
    intent.scenario.config["sources"].append(source)
    second.target_id = source["source_id"]
    second.parameters["target_quaternion_wxyz"] = target.as_quat(scalar_first=True).tolist()
    second.windows = [TimeWindow(name="second", start_s=140., end_s=143.)]
    return intent


def main():
    receipts = {}
    for name, intent in (("scan_3660s", scan_intent()), ("automatic_slew", two_directions_intent())):
        twin = RecordedNativeTwin()
        plan = GdsScheduler(spacecraft_twin=twin).plan(intent)
        if plan.status != "FEASIBLE":
            raise RuntimeError({"case": name, "status": plan.status, "violations": [v.to_dict() for v in plan.violations]})
        result = twin.simulate_nominal(plan)
        if not result.success:
            raise RuntimeError("Final native rollout not confirmed")
        science = SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(result))
        receipts[name] = {"plan": plan.to_dict(), "probes": twin.probes, "science": science.to_dict(),
                          "installation": twin.twin.simulator.status()["active"]}
    return receipts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = main()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({name: {"status": row["plan"]["status"], "native_probes": len(row["probes"]),
        "rejected_probes": sum(not p["success"] for p in row["probes"]), "science_metrics": row["science"]["metrics"]}
        for name, row in result.items()}, ensure_ascii=False, indent=2))
