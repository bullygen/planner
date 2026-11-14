"""Spacecraft: событие во время первой экспозиции → новая цель → native L3.

python tutorials/spacecraft/03_spacecraft_target_event.py --output build/certification/target-event.json
Нужны закреплённые GDS/SOAP. Прибор и состояние учебные; две реальные команды
stop по 1200 s проверяют событийный workflow, не научную чувствительность.
"""

import argparse
import json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import BlockContract, Goals, MissionProject, ScheduleCandidate
from mission_planner.domain.hierarchy import configuration_hash
from mission_planner.domain.plans import freeze_selection, insert_block, require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft import goals_from_catalogue
from mission_planner.scenarios.svlbi import demo_resources


def main(output, project_output=None):
    """Полный native replay сохраняет начатую экспозицию и исходный контракт."""
    intent = demo_intent(exposure_s=1200., scan_count=1)
    # Явно включён учёт завершённой экспозиции; это не модель чувствительности.
    intent.scenario.profile.observation = 'single_dish'
    intent.scenario.profile.science = 'single_dish_completion'
    intent.scenario.horizon_s = 2500.
    intent.scenario.config["soap_payload"]["simulation"]["interval"] = 2500.
    intent.scenario.config["resources"] = demo_resources(2500.)
    source = intent.scenario.config["sources"][0]
    source.update(mode="point", scientific_value=2., priority=1., urgency=.25, low_priority_too=False)
    contract = {"required_exposure_s": 1200., "roll_rad": 0., "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False,
        "instrument": {"name": "synthetic-sd-receiver", "provenance": {"synthetic": True},
                       "exclusive_resources": ["sd-receiver"], "additional_power_w": 20.,
                       "bands": [], "recording_streams": []}}
    orientation = {"telescope_axis_body": [1., 0., 0.], "reference_axis_body": [0., 0., 1.]}
    original_window = intent.goals.get_items()[0].windows
    intent.goals = goals_from_catalogue([source], 2500., contracts={source["source_id"]: contract},
        orientation=orientation, time_quantum_s=1., optional=False)
    intent.goals.get_items()[0].windows = original_window
    plan = GdsScheduler().plan(intent)
    require_checked(plan)
    block = freeze_selection(plan, [a.name for a in plan.actions], name="first-exposure", contract=BlockContract(
        name="native-initial-configuration", validated_config_hashes=[configuration_hash(plan.scenario)]))
    parent = insert_block(ScheduleCandidate(name="mission", scenario=plan.scenario.clone(), goals=Goals(name="goals")),
                          block, min(a.start_s for a in plan.actions), {}, name="before-event")
    parent = check_schedule(parent, dynamics=True)
    require_checked(parent)
    timestamp = datetime.fromisoformat(parent.scenario.epoch_utc.replace("Z", "+00:00")) + timedelta(seconds=600.)
    event = {"type": "add_target_of_opportunity", "at_utc": timestamp.isoformat(),
             "target": {"source": deepcopy(source) | {"source_id": "new-transient", "low_priority_too": True, "priority": .1},
                        "duration_s": 1200., "windows_s": [[1260., 2500.]], "contract": contract,
                        "orientation": orientation, "optional": True}}
    project = MissionProject(name="target-event-tutorial"); project.add_item(parent)
    planner = MissionPlanner(project)
    updated = planner.run_task(parent, event=event, window_s=[1260., 2500.], task='add_target_of_opportunity')
    require_checked(updated)
    execution = planner.simulate(updated)
    science = planner.infer(planner.synthesize(execution))
    assert execution.success and updated.diagnostics["mission_event"]["outcome"] == "scheduled"
    assert updated.blocks[0].node.to_dict() == parent.blocks[0].node.to_dict()
    assert next(a for a in updated.actions if a.name == parent.actions[0].name).to_dict() == parent.actions[0].to_dict()
    receipt = {"status": updated.status, "event": updated.diagnostics["mission_event"],
               "block_revalidation": updated.blocks[0].configuration_revalidation,
               "actions": [{"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s, "locked": a.locked} for a in updated.actions],
               "twin_success": execution.success, "science_metrics": science.metrics,
               "soap_result": execution.provenance["soap_result"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    if project_output:
        project_output.parent.mkdir(parents=True, exist_ok=True)
        project_output.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(json.dumps({"status": updated.status, "event_outcome": receipt["event"]["outcome"],
                      "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/target-event.json"))
    parser.add_argument("--project-output", type=Path)
    args = parser.parse_args()
    main(args.output, args.project_output)
