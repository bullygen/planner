"""Examine the 20-minute spacecraft observation, the slew and the calibration.
Examine the L4 execution mask.

Калибратор и измерения синтетические. Пример проверяет исполнение плана в SOAP.
Для оценки ошибок потока и фазы нужны модели приёмника и шума.
"""

from planner.errors import error_code
from planner.domain.simulation import native_result_view
import argparse
import json
from copy import deepcopy
from pathlib import Path
from planner import MissionPlanner
from planner.domain import BlockContract, Goals, MissionProject, ScheduleCandidate
from planner.plugins.science.data_products import CALIBRATION, table_product
from planner.domain.hierarchy import configuration_hash, node_hash
from planner.domain.plans import freeze_selection, insert_block, require_checked
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def calibrated_intent():
    """Задать требования к экспозиции, прибору и качеству калибратора."""
    intent = build_spacecraft_input(exposure_s=1200.0, scan_count=1)
    intent.snapshot.profile.observation = "single_dish"
    intent.snapshot.profile.science = "single_dish_completion"
    snapshot = intent.snapshot
    snapshot.horizon_s = 1360.0
    snapshot.config["resources"] = resource_inputs(snapshot.horizon_s)
    snapshot.config["transition"]["idle_hold_parameters"] = {"additional_power_w": 20.0}
    snapshot.config["orientation"]["reference_axis_body"] = [0.0, 0.0, 1.0]
    target = snapshot.config["sources"][0]
    calibrator = dict(
        deepcopy(target),
        source_id="synthetic-calibrator",
        ra_rad=target["ra_rad"] + 0.001,
        priority=1.0,
        roles=["flux"],
        measurements={
            "GP2": {
                "epoch_utc": snapshot.epoch_utc,
                "evidence_ref": "synthetic_fixture_not_an_alma_measurement",
                "flux_jy": 2.0,
                "compact_fraction": 0.9,
                "fractional_variability": 0.01,
            }
        },
    )
    rejected = deepcopy(calibrator)
    rejected["source_id"] = "synthetic-variable-source"
    rejected["measurements"]["GP2"]["fractional_variability"] = 0.5
    contract = {
        "required_exposure_s": 30.0,
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-calibration-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "bands": ["GP2"],
            "recording_streams": [],
            "additional_power_w": 20.0,
        },
    }
    snapshot.config["calibration"] = {
        "catalogue": table_product(CALIBRATION,
            name="synthetic-calibrators", sources=[calibrator, rejected]
        ).to_dict(),
        "contracts": {calibrator["source_id"]: deepcopy(contract), rejected["source_id"]: deepcopy(contract)},
        "selection_order": ["omitted_priority", "slew_s"],
        "max_combinations": 8,
    }
    goal = intent.goals.get_items()[0]
    goal.parameters.update(
        bands=["GP2"],
        flag_is_calibration_needed=True,
        calibration_request={
            "role": "flux",
            "position": "after",
            "min_gap_s": 2.0,
            "max_gap_s": 180.0,
            "bands": ["GP2"],
            "max_separation_deg": 5.0,
            "minimum_flux_jy": {"GP2": 1.0},
            "minimum_compactness": 0.8,
            "max_fractional_variability": 0.1,
            "max_measurement_age_days": 30.0,
        },
    )
    return intent


def reuse_calibrated_plan(source, project):
    """Повторить блок с новыми ID в той же конфигурации аппарата.

    Исходное дерево остаётся неизменным. Вставка создаёт DRAFT; затем отдельно
    выполняются L3 и L4. Утверждение о точности калибровки из этого не следует.
    """
    block = freeze_selection(
        source,
        [a.name for a in source.actions],
        name="calibrated-block",
        contract=BlockContract(
            name="same-context", validated_config_hashes=[configuration_hash(source.snapshot)]
        ),
    )
    empty = ScheduleCandidate(name="empty-reuse", snapshot=source.snapshot.clone(), goals=Goals(name="empty"))
    placed = insert_block(
        empty,
        block,
        min((a.start_s for a in source.actions)),
        {},
        name="reused-calibration",
        placement_id="second-experiment",
    )
    twin = SoapTwin()
    checked = check_schedule(placed, dynamics=True, twin=twin)
    require_checked(checked)
    execution = twin.simulate_nominal(checked)
    dataset = SingleDishObservationEngine().generate(execution)
    if (
        not execution.success
        or not dataset.records
        or (not all((record["calibration_executed"] for record in dataset.records)))
    ):
        raise RuntimeError(f"{error_code('EXAMPLE_CALIBRATION_UNCONFIRMED')}: Повторно вставленная калибровочная цепочка не подтверждена")
    for item in (block, checked, execution, dataset):
        project.add_item(item)
    return {
        "status": checked.status,
        "native_success": execution.success,
        "new_goal_ids": [a.goal_id for a in checked.actions],
        "source_node_hash": node_hash(block),
        "placed_node_hash": node_hash(checked.blocks[0].node),
        "science_records": dataset.records,
        "soap_result": native_result_view(execution.provenance["soap_result"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/calibration-native.json"))
    parser.add_argument("--project-output", type=Path)
    parser.add_argument(
        "--reuse-block", action="store_true", help="Проверить повторную вставку калибровочной цепочки"
    )
    args = parser.parse_args()
    project = MissionProject(name="calibration-example")
    intent = calibrated_intent()
    project.add_item(intent)
    planner = MissionPlanner(project)
    evaluation = planner.evaluate(intent)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not evaluation.feasible:
        args.output.write_text(
            json.dumps(
                {
                    "status": evaluation.schedule.status,
                    "feasible": False,
                    "violations": [v.to_dict() for v in evaluation.schedule.violations],
                    "diagnostics": evaluation.schedule.diagnostics,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    require_checked(evaluation.schedule)
    if not evaluation.feasible or not evaluation.twin.success:
        raise RuntimeError(f"{error_code('EXAMPLE_CALIBRATION_UNCONFIRMED')}: Калибровочная цепочка не подтверждена L3")
    result = {
        "status": evaluation.schedule.status,
        "twin_success": evaluation.twin.success,
        "actions": [
            {"goal_id": a.goal_id, "kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s}
            for a in evaluation.schedule.actions
        ],
        "executed": [a.goal_id for a in evaluation.twin.executed_actions],
        "selection": evaluation.schedule.diagnostics["calibration_selection"],
        "science": evaluation.science.metrics,
        "science_fidelity": evaluation.science.fidelity,
        "soap_result": native_result_view(evaluation.twin.provenance["soap_result"]),
    }
    if args.reuse_block:
        result["reused_block"] = reuse_calibrated_plan(evaluation.schedule, project)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    if args.project_output:
        args.project_output.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(
        json.dumps(
            {"output": str(args.output), "status": result["status"], "actions": result["actions"]},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
