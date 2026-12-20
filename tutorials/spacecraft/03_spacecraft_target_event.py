"""Spacecraft: событие во время первой экспозиции, новая цель, native L3.

python tutorials/spacecraft/03_spacecraft_target_event.py --output build/certification/target-event.json
GDS планирует первую экспозицию внутри исходного сеанса. Во время экспозиции
приходит запрос ещё на 1200 с. SOAP проверяет обе команды и состояние аппарата.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from planner import MissionPlanner
from planner.domain import BlockContract, Goals, MissionProject, ScheduleCandidate
from planner.domain.hierarchy import configuration_hash
from planner.domain.plans import freeze_selection, insert_block, require_checked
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
def main(output, project_output=None):
    """Полный native replay сохраняет начатую экспозицию и исходный контракт."""
    intent = build_spacecraft_input(exposure_s=1200.0, scan_count=1)
    intent.snapshot.profile.observation = "single_dish"
    intent.snapshot.profile.science = "single_dish_completion"
    # Модель аппарата и профиль питания охватывают всю миссию, включая первый сеанс.
    mission_horizon_s = 2500.0
    intent.snapshot.config["soap_payload"]["simulation"]["interval"] = mission_horizon_s
    intent.snapshot.config["resources"] = resource_inputs(mission_horizon_s)
    source = intent.snapshot.config["sources"][0]
    source.update(mode="point", scientific_value=2.0, priority=1.0, urgency=0.25, low_priority_too=False)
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
    orientation = {"telescope_axis_body": [1.0, 0.0, 0.0], "reference_axis_body": [0.0, 0.0, 1.0]}
    intent.goals = goals_from_catalogue(
        [source],
        intent.snapshot.horizon_s,
        contracts={source["source_id"]: contract},
        orientation=orientation,
        time_quantum_s=1.0,
        optional=False,
    )
    project = MissionProject(name="target-event-tutorial")
    planner = MissionPlanner(project)
    plan = planner.schedule(intent)
    require_checked(plan)
    block = freeze_selection(
        plan,
        [a.name for a in plan.actions],
        name="first-exposure",
        contract=BlockContract(
            name="native-initial-configuration", validated_config_hashes=[configuration_hash(plan.snapshot)]
        ),
    )
    # Первая экспозиция уже принята в своём сеансе. Продлеваем наблюдения до 2500 с.
    mission = plan.snapshot.clone()
    mission.horizon_s = mission_horizon_s
    parent = insert_block(
        ScheduleCandidate(name="mission", snapshot=mission, goals=Goals(name="goals")),
        block,
        min((a.start_s for a in plan.actions)),
        {},
        name="before-event",
    )
    parent = planner.check(parent)
    require_checked(parent)
    assert parent.actions[0].start_s <= 600.0 < parent.actions[0].get_end_s()
    timestamp = datetime.fromisoformat(parent.snapshot.epoch_utc.replace("Z", "+00:00")) + timedelta(
        seconds=600.0
    )
    event = {
        "type": "add_target_of_opportunity",
        "at_utc": timestamp.isoformat(),
        "target": {
            "source": deepcopy(source)
            | {"source_id": "new-transient", "low_priority_too": True, "priority": 0.1},
            "duration_s": 1200.0,
            "contract": contract,
            "orientation": orientation,
            "optional": True,
        },
    }
    remaining = [max(a.get_end_s() for a in parent.actions), parent.snapshot.horizon_s]
    updated = planner.run_task(parent, event=event, window_s=remaining, task="add_target_of_opportunity")
    require_checked(updated)
    execution = planner.simulate(updated)
    science = planner.infer(planner.synthesize(execution))
    assert execution.success and updated.diagnostics["mission_event"]["outcome"] == "scheduled"
    assert updated.blocks[0].node.to_dict() == parent.blocks[0].node.to_dict()
    assert (
        next((a for a in updated.actions if a.name == parent.actions[0].name)).to_dict()
        == parent.actions[0].to_dict()
    )
    receipt = {
        "status": updated.status,
        "event": updated.diagnostics["mission_event"],
        "block_revalidation": updated.blocks[0].configuration_revalidation,
        "actions": [
            {"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s, "locked": a.locked}
            for a in updated.actions
        ],
        "twin_success": execution.success,
        "science_metrics": science.metrics,
        "soap_result": native_result_view(execution.provenance["soap_result"]),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    if project_output:
        project_output.parent.mkdir(parents=True, exist_ok=True)
        project_output.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(
        json.dumps(
            {"status": updated.status, "event_outcome": receipt["event"]["outcome"], "output": str(output)},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/target-event.json"))
    parser.add_argument("--project-output", type=Path)
    args = parser.parse_args()
    main(args.output, args.project_output)
