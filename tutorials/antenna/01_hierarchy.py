"""Антенная сеть: вложенный immutable блок, перенос сеанса и rolling repair.

Запуск: python tutorials/antenna/01_hierarchy.py. Внешние телеметрические envelopes
здесь пусты: tutorial демонстрирует структуру, а фактическую механику проверяет
антенный L3 на каждом новом размещении. Это synthetic sandbox, не flight receipt.
"""

import json

from planner import MissionPlanner
from planner.domain import BlockContract, Goals, MissionProject, PlanNode, ScheduleCandidate, TimeWindow
from planner.domain.hierarchy import configuration_hash
from planner.domain.plans import require_checked
from planner.presets.antenna import network_scan_program


def build_antenna_input(*, seed=42, scan_count=8):
    """Учебная сеть из трёх синтетических станций с одинаковыми приводами."""
    station = {
        "initial_state": {"az_deg": 180., "el_deg": 45.},
        "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
        "min_elevation_deg": 10.,
        "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
        "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5.,
        "settle_s": 2.,
    }
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5.,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
    }
    # Максимизируем время сканов и охват целей, минимизируем суммарное время станций.
    return network_scan_program(
        seed=seed, scan_count=scan_count, duration_s=25., config=config,
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=float(scan_count * 120 + 60), time_quantum_s=5.,
        station=station, locations_deg=[(-20, 40), (0, 55), (30, 45)], altitude_m=100.,
        offsets_rad_dec_deg=[(-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)],
    )


def main():
    project = MissionProject(name="hierarchy-tutorial")
    intent = build_antenna_input(scan_count=2)
    project.add_item(intent)
    planner = MissionPlanner(project)
    source = planner.schedule(intent)
    require_checked(source)
    ordered = sorted(source.actions, key=lambda action: action.start_s)
    origin = min(a.start_s for a in source.actions)
    contract = BlockContract(name="scan-contract", duration={"nominal": ordered[0].duration_s, "quantiles": {}},
        start_windows=[TimeWindow(name="start-range", start_s=origin, end_s=origin + 15.)],
        allowed_external_transitions=["science_scan"],
        validated_config_hashes=[configuration_hash(source.scenario)])
    block = planner.freeze(source, action_ids=[ordered[0].name], name="first-scan", contract=contract.to_dict())
    reference = planner.reference_block(block)
    # Первый scan защищён собственной immutable версией внутри FREE сеанса.
    # Второй scan — внешнее действие относительно ребёнка и остаётся редактируемым.
    second = ordered[1].clone()
    second.start_s -= origin
    goals = Goals(name="session-goals")
    goals.add(source.goals.get(second.goal_id).clone())
    session = PlanNode(name="two-scans", level="session", children=[reference], actions=[second], goals=goals)
    project.add_item(session)
    target = ScheduleCandidate(name="new-session", scenario=source.scenario.clone(), goals=Goals(name="new-goals"))
    project.add_item(target)
    inserted = planner.insert_block(target, block_name=session.name, placement_id="session-1", start_s=origin,
                                    recheck=True)
    checked = planner.check(inserted)
    require_checked(checked)
    moved = planner.move_block(checked, placement_id="session-1", start_s=origin + 5.)
    repaired = planner.repair(moved)
    require_checked(repaired)
    rolling = planner.advance_horizon(repaired, past_until_s=min(a.start_s for a in repaired.actions) + 5.)
    final = planner.repair(rolling)
    require_checked(final)
    return {"status": final.status,
            "block_hash_unchanged": final.blocks[0].node.children[0].reference_hash == reference.reference_hash,
            "nested_allowed_transitions": final.blocks[0].node.children[0].contract.allowed_external_transitions,
            "past_until_s": final.scenario.config["past_until_s"],
            "actions": [a.to_dict() for a in final.actions], "msb_requests": len(planner.journal.entries)}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
