"""Короткие проверки ICRF3/ScanIntent/L1; полный каталог и суточный сеанс не запускаются."""

from planner.domain.data import DataProduct

import math
from pathlib import Path

import numpy as np
import pytest

from planner.physics.astrometry.icrf3 import parse_icrf3_sx
from planner import MissionPlanner
from planner.errors import PlannerError
from planner.plugins.outer.optimization.nsga import DecisionCodec
from planner.plugins.scheduler.antenna.antenna_candidates import candidate_intent
from planner.plugins.scheduler.antenna.antenna_candidates import propose_scan_intents
from tests.fixtures.antenna import demo_intent
from planner.storage.local_project_store import ProjectStore

DATA = Path(__file__).parent.joinpath("fixtures/icrf3/sx-three-sources.txt").read_bytes()


def test_icrf_coordinates_uncertainty_units_and_missing_flux():
    rows = parse_icrf3_sx(DATA)
    assert len(rows) == 3 and rows[2]["defining"] and not rows[0]["defining"]
    assert rows[0]["ra_rad"] == pytest.approx(math.radians(20.39997606 / 3600. * 15))
    assert rows[0]["dec_rad"] == pytest.approx(-math.radians(32 + 21/60 + 1.2337415/3600))
    assert np.sqrt(rows[0]["coordinate_covariance_rad2"][0][0]) == pytest.approx(math.radians(.00000804 * 15/3600))
    assert rows[0]["quality"]["flux_density"] is None
    assert rows[0]["quality"]["structure_index"] is None
    negative_zero = parse_icrf3_sx(DATA.replace(b"-32 21", b"-00 21"))
    assert negative_zero[0]["dec_rad"] < 0


@pytest.mark.parametrize("bad", [DATA.replace(b"for 3", b"for 4"), DATA.replace(b"00 00 20.", b"24 00 20."),
    DATA.replace(b"-0.0602", b"1.0602"), DATA.replace(b"0.00000804", b"NaN"),
    DATA.replace(b"  D    ", b"  X    ")])
def test_corrupted_catalogue_fails(bad):
    with pytest.raises(PlannerError, match="ICRF3_FORMAT_INVALID"):
        parse_icrf3_sx(bad)


def test_msb_import_and_explicit_candidates_preserve_template(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create("antenna-import")
    template = demo_intent(scan_count=2)
    project.add_item(template)
    (store.project_path(project.name) / "files" / "sources.txt").write_bytes(DATA)
    planner = MissionPlanner(project, artifact_store=store)
    catalogue = planner.run_task(template, file_path="sources.txt", task='import_icrf3')
    before = template.to_dict()
    requests = [{"candidate_id": "one", "source_id": catalogue.data["sources"][0]["source_id"],
        "station_ids": [s["station_id"] for s in template.snapshot.config["stations"]],
        "duration_s": 25., "preferred_start_s": 60., "flexibility_s": 15.}]
    result = planner.run_task(template, catalogue_name=catalogue.name, scan_intents=requests, task='generate_antenna_candidates')
    assert template.to_dict() == before and result.initial_schedule is None
    goal = result.goals.get("one")
    assert goal.optional and (goal.windows[0].start_s, goal.windows[0].end_s) == (45., 100.)
    unplaced = {key: value for key, value in requests[0].items() if key not in {"preferred_start_s", "flexibility_s"}}
    from_catalogue = planner.run_task(template, catalogue_name=catalogue.name, scan_intents=[unplaced], task='generate_antenna_candidates')
    assert from_catalogue.goals.get("one").windows == []
    assert from_catalogue.initial_schedule is None and from_catalogue.decisions == {}
    assert result.snapshot.config["sources"] == catalogue.data["sources"]
    assert store.read_artifact(project.name, catalogue.artifacts["source"]) == DATA
    assert DataProduct.from_dict(catalogue.to_dict()).to_dict() == catalogue.to_dict()
    invalid = dict(requests[0], station_ids=requests[0]["station_ids"][:2])
    with pytest.raises(PlannerError, match="ANTENNA_CANDIDATES_INVALID"):
        candidate_intent(template, catalogue, [invalid])
    template.snapshot.config["constraints"] = [{"kind": "hard", "expression": {
        "kind": "precedence", "before": "scan-0", "after": "scan-1"}}]
    with pytest.raises(PlannerError, match="ANTENNA_CONSTRAINT_TARGET_INVALID"):
        candidate_intent(template, catalogue, requests)


def test_proposals_are_seeded_bounded_and_do_not_claim_visibility():
    snapshot = demo_intent(scan_count=2).snapshot
    parameters = dict(source_ids=["a", "b"], station_ids=["A", "B", "C"], start_s=60., end_s=280.,
        cadence_s=60., duration_s=25., flexibility_s=10., seed=7, max_candidates=5)
    first = propose_scan_intents(snapshot, **parameters)
    assert first == propose_scan_intents(snapshot, **parameters)
    assert [r["preferred_start_s"] for r in first] == [60., 120., 180., 240.]
    assert all(r["optional"] for r in first)
    independent = dict(parameters)
    del independent["flexibility_s"]
    free = propose_scan_intents(snapshot, **independent)
    assert [r["source_id"] for r in free] == [r["source_id"] for r in first]
    assert all("preferred_start_s" not in request and "flexibility_s" not in request for request in free)
    with pytest.raises(PlannerError, match="ANTENNA_CANDIDATE_BUDGET"):
        propose_scan_intents(snapshot, **(parameters | {"max_candidates": 2}))


def test_l1_source_choice_is_discrete_and_snapshot_specific():
    template = demo_intent(scan_count=2)
    sources = [s["source_id"] for s in template.snapshot.config["sources"]]
    spec = {"kind": "source_choice", "goal_id": "scan-0", "type": "int", "bounds": [0, len(sources)-1], "choices": sources}
    codec = DecisionCodec(template, [spec])
    assert codec.decode([2]).goals.get("scan-0").target_id == sources[2]
    assert template.goals.get("scan-0").target_id == sources[0]
    changed = template.clone()
    changed.snapshot.domain = "svlbi"
    with pytest.raises(PlannerError, match="ANTENNA_CHOICE_INVALID"):
        DecisionCodec(changed, [spec]).decode([1])


def test_station_choice_checks_minimum_and_returns_actual_repaired_choice():
    from planner.domain import Action, PlanEvaluation, ScheduleCandidate
    template = demo_intent(scan_count=1)
    original = [s["station_id"] for s in template.snapshot.config["stations"]]
    fourth = dict(template.snapshot.config["stations"][0], station_id="fourth")
    template.snapshot.config["stations"].append(fourth)
    choices = [original, [*original[:2], "fourth"]]
    spec = {"kind": "station_subset_choice", "goal_id": "scan-0", "type": "int", "bounds": [0, 1], "choices": choices}
    codec = DecisionCodec(template, [spec])
    variant = codec.decode([1])
    assert variant.goals.get("scan-0").resources == choices[1]
    goal = variant.goals.get("scan-0")
    plan = ScheduleCandidate(name="fixture", snapshot=variant.snapshot, goals=variant.goals,
        actions=[Action(name="scan-0", goal_id="scan-0", target_id=goal.target_id, kind=goal.kind,
                        start_s=60., duration_s=25., resources=choices[1])])
    result = PlanEvaluation(name="fixture", schedule=plan, feasible=True)
    assert codec.repaired([0], result).tolist() == [1.]
    spec["choices"] = [original, original[:2]]
    with pytest.raises(PlannerError, match="STATION_CHOICE_INVALID"):
        DecisionCodec(template, [spec]).decode([1])
