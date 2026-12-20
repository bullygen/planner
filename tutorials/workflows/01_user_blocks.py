"""Свой блок наблюдений и два явно выбранных канала анализа одного исполнения.

Весь аппарат и его физические входы заданы в этом файле. Программа строится
общими freeze/insert_block/simulate, без специального импорта КРСДБ-сеанса.
L4 здесь явно номинальный: проверяются раздельные области данных, не наука.
"""

import argparse
import json
from pathlib import Path
from planner import MissionPlanner
from planner.domain import BlockContract, Goals, MissionProject, ScheduleCandidate
from planner.domain.hierarchy import configuration_hash, node_hash
from planner.domain.plans import require_checked
from planner.presets.spacecraft import build_spacecraft_input


def main(output):
    # Один физический мир и общая эпоха для всех действий.
    intent = build_spacecraft_input(scan_count=2, exposure_s=4.0)
    intent.name = "my-observations"
    first, point = intent.goals.get_items()
    project = MissionProject(name="user-blocks")
    project.add_item(intent)
    planner = MissionPlanner(project)
    source = planner.schedule(intent)
    require_checked(source)
    selected = [
        a
        for a in source.actions
        if a.goal_id == first.name
        or a.parameters.get("hold_for") == first.name
        or a.parameters.get("transition_to") == first.name
    ]
    origin = min(a.start_s for a in selected)
    duration = max(a.get_end_s() for a in selected) - origin
    contract = BlockContract(
        name="my-block-contract",
        duration={"nominal": duration},
        validated_config_hashes=[configuration_hash(source.snapshot)],
        allowed_external_transitions=["point", "science_scan", "service_scan", "slew", "attitude_hold"],
    )
    block = planner.freeze(
        source, action_ids=[a.name for a in selected], name="my-block", contract=contract.to_dict()
    )
    remaining = Goals(name="remaining-goals")
    selected_names = {a.name for a in selected}
    remaining_actions = [a.clone() for a in source.actions if a.name not in selected_names]
    for goal in source.goals.get_items():
        if goal.name in {a.goal_id for a in remaining_actions}:
            remaining.add(goal.clone())
    target = ScheduleCandidate(
        name="assembled", snapshot=source.snapshot.clone(), goals=remaining, actions=remaining_actions
    )
    project.add_item(target)
    inserted = planner.insert_block(
        target, block_name=block.name, placement_id="observation-block", start_s=origin, recheck=True
    )
    checked = planner.check(inserted)
    require_checked(checked)
    execution = planner.simulate(checked)
    assert execution.success
    block_goals = list(checked.blocks[0].goal_map.values())
    channels = [
        {
            "channel_id": "block",
            "domain": "spacecraft",
            "goal_ids": block_goals,
            "observation": "workflow_observation",
            "science": "workflow_science",
        },
        {
            "channel_id": "point",
            "domain": "spacecraft",
            "goal_ids": [point.name],
            "observation": "workflow_observation",
            "science": "workflow_science",
        },
    ]
    # Для научного анализа выберите свои L4 и science_config в тех же строках.
    analyzed = planner.run_task(execution, task="analyze_execution_channels", channels=channels)
    assert analyzed.data["workflow_status"] == "COMPLETE"
    for channel, result in zip(channels, analyzed.data["channels"], strict=True):
        expected = sum(a.goal_id in channel["goal_ids"] for a in execution.executed_actions)
        assert result["metrics"]["processed_records"] == expected
    assert node_hash(checked.blocks[0].node) == node_hash(block)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(project.to_dict(), ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {"native_success": execution.success, "channels": analyzed.data["channels"]}, ensure_ascii=False
        )
    )
    return project


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/user-blocks.json"))
    main(parser.parse_args().output)
