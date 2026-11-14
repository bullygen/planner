"""Spacecraft: 20-min point → native slew → calibration → L4 execution mask.

Калибратор и измерения синтетические. Проверяется исполнение цепочки SOAP;
достигнутая ошибка потока/фазы не оценивается без модели приёмника и шума.
"""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import BlockContract, Goals, MissionProject, ScheduleCandidate
from mission_planner.scenarios.data_products import calibration_catalogue
from mission_planner.domain.hierarchy import configuration_hash, node_hash
from mission_planner.domain.plans import freeze_selection, insert_block, require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.svlbi import demo_resources


def calibrated_intent():
    """Все научные пороги, интервалы и приборные параметры заданы явно."""
    intent = demo_intent(exposure_s=1200., scan_count=1)
    # Явное подключение масок и учёта экспозиции; точность калибровки не моделируется.
    intent.scenario.profile.observation = 'single_dish'
    intent.scenario.profile.science = 'single_dish_completion'
    scenario = intent.scenario
    scenario.horizon_s = 1360.
    scenario.config["resources"] = demo_resources(scenario.horizon_s)
    # После разворота до окна калибратора требуется явное удержание ориентации.
    # Его учебная дополнительная мощность входит в тот же ресурсный расчёт.
    scenario.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    scenario.config["orientation"]["reference_axis_body"] = [0., 0., 1.]
    target = scenario.config["sources"][0]
    calibrator = dict(deepcopy(target), source_id="synthetic-calibrator", ra_rad=target["ra_rad"] + .001,
        priority=1., roles=["flux"], measurements={"GP2": {"epoch_utc": scenario.epoch_utc,
            "evidence_ref": "synthetic_fixture_not_an_alma_measurement", "flux_jy": 2.,
            "compact_fraction": .9, "fractional_variability": .01}})
    rejected = deepcopy(calibrator)
    rejected["source_id"] = "synthetic-variable-source"
    rejected["measurements"]["GP2"]["fractional_variability"] = .5
    contract = {"required_exposure_s": 30., "windows_s": [[1324., 1354.]], "roll_rad": 0.,
                "pointing_tolerance_rad": 1e-4, "partial_science_allowed": False,
                "instrument": {"name": "synthetic-calibration-receiver", "provenance": {"synthetic": True},
                    "exclusive_resources": ["receiver"], "bands": ["GP2"], "recording_streams": [], "additional_power_w": 20.}}
    scenario.config["calibration"] = {
        "catalogue": calibration_catalogue(name="synthetic-calibrators", sources=[calibrator, rejected]).to_dict(),
        "contracts": {calibrator["source_id"]: deepcopy(contract), rejected["source_id"]: deepcopy(contract)},
        "selection_order": ["omitted_priority", "slew_s"], "max_combinations": 8}
    goal = intent.goals.get_items()[0]
    goal.parameters.update(bands=["GP2"], flag_is_calibration_needed=True, calibration_request={
        "role": "flux", "position": "after", "min_gap_s": 2., "max_gap_s": 180., "bands": ["GP2"],
        "max_separation_deg": 5., "minimum_flux_jy": {"GP2": 1.}, "minimum_compactness": .8,
        "max_fractional_variability": .1, "max_measurement_age_days": 30.})
    return intent


def reuse_calibrated_plan(source, project):
    """Повторить блок с новыми ID, не меняя доступное окно калибратора.

Исходное дерево остаётся неизменным. Вставка создаёт DRAFT; затем отдельно
выполняются L3 и L4. Утверждение о точности калибровки из этого не следует.
"""
    block = freeze_selection(source, [a.name for a in source.actions], name='calibrated-block',
        contract=BlockContract(name='same-context', validated_config_hashes=[configuration_hash(source.scenario)]))
    empty = ScheduleCandidate(name='empty-reuse', scenario=source.scenario.clone(), goals=Goals(name='empty'))
    placed = insert_block(empty, block, min(a.start_s for a in source.actions), {}, name='reused-calibration',
                          placement_id='second-experiment')
    twin = SoapTwin()
    checked = check_schedule(placed, dynamics=True, spacecraft_twin=twin)
    require_checked(checked)
    execution = twin.simulate_nominal(checked)
    dataset = SingleDishObservationEngine().generate(execution)
    if not execution.success or not dataset.records or not all(record['calibration_executed'] for record in dataset.records):
        raise RuntimeError('Повторно вставленная калибровочная цепочка не подтверждена')
    for item in (block, checked, execution, dataset):
        project.add_item(item)
    return {'status': checked.status, 'native_success': execution.success,
            'new_goal_ids': [a.goal_id for a in checked.actions],
            'source_node_hash': node_hash(block), 'placed_node_hash': node_hash(checked.blocks[0].node),
            'science_records': dataset.records, 'soap_result': execution.provenance['soap_result']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/calibration-native.json"))
    parser.add_argument("--project-output", type=Path)
    parser.add_argument("--reuse-block", action='store_true', help='Проверить повторную вставку калибровочной цепочки')
    args = parser.parse_args()
    project = MissionProject(name="calibration-example")
    intent = calibrated_intent()
    project.add_item(intent)
    planner = MissionPlanner(project)
    evaluation = planner.evaluate(intent)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not evaluation.feasible:
        args.output.write_text(json.dumps({
            'status': evaluation.schedule.status, 'feasible': False,
            'violations': [v.to_dict() for v in evaluation.schedule.violations],
            'diagnostics': evaluation.schedule.diagnostics,
        }, ensure_ascii=False, indent=2))
    require_checked(evaluation.schedule)
    if not evaluation.feasible or not evaluation.twin.success:
        raise RuntimeError("Калибровочная цепочка не подтверждена L3")
    result = {"status": evaluation.schedule.status, "twin_success": evaluation.twin.success,
        "actions": [{"goal_id": a.goal_id, "kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s}
                    for a in evaluation.schedule.actions],
        "executed": [a.goal_id for a in evaluation.twin.executed_actions],
        "selection": evaluation.schedule.diagnostics["calibration_selection"],
        "science": evaluation.science.metrics, "science_fidelity": evaluation.science.fidelity,
        "soap_result": evaluation.twin.provenance["soap_result"]}
    if args.reuse_block:
        result['reused_block'] = reuse_calibrated_plan(evaluation.schedule, project)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    if args.project_output:
        args.project_output.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(json.dumps({"output": str(args.output), "status": result["status"], "actions": result["actions"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
