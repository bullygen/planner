"""Антенная сеть: вложенный immutable блок, перенос сеанса и rolling repair.

Запуск: python tutorials/antenna/01_hierarchy.py. Внешние телеметрические envelopes
здесь пусты: tutorial демонстрирует структуру, а фактическую механику проверяет
антенный L3 на каждом новом размещении. Это synthetic sandbox, не flight receipt.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import BlockContract, Goals, MissionProject, PlanNode, ScheduleCandidate, TimeWindow
from mission_planner.domain.hierarchy import configuration_hash
from mission_planner.domain.plans import require_checked


import math
import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    ObservationGoal,
    ScenarioSnapshot,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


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
