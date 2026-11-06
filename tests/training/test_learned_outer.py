"""Preselection не записывает surrogate objectives в pymoo archive и переживает replay."""

import numpy as np

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def test_offspring_screening_replays_only_actual_scientific_evaluations(tmp_path):
    intent = demo_intent(scan_count=2)
    intent.scenario.config["objectives"] = intent.scenario.config["objectives"][:1]
    project = MissionProject(name="outer-screening"); project.add_item(intent)
    planner = MissionPlanner(project)
    variables = [{"kind": "preferred_start", "goal_id": f"scan-{i}", "bounds": [60. + i*120, 75. + i*120]} for i in range(2)]
    engine = OuterOptimizer()
    selections = []

    def selector(candidates, count, generation):
        # Fixture проверяет границу solver, не качество learned model. Чужой RNG
        # внутри scorer не должен менять ask/tell после resume.
        np.random.seed(123 + generation)
        selected = list(range(len(candidates) - count, len(candidates)))
        selections.append(selected)
        return selected, {"fixture": "last_candidates"}

    first = engine.optimize(intent, variables, planner.evaluate, tmp_path, generations=2, population=4,
                            candidate_selector=selector, selector_contract={"fixture": True}, offspring_multiplier=2)
    assert first["screened_candidates"] == 12 and first["evaluation_count"] == 8
    assert first["feasible_count"] == 8 and selections

    def forbidden(*_):
        raise AssertionError("Resume повторно вызвал screening или L2–L4")

    repeated = engine.optimize(intent, variables, forbidden, tmp_path, generations=2, population=4,
                               candidate_selector=forbidden, selector_contract={"fixture": True}, offspring_multiplier=2)
    assert repeated == first
