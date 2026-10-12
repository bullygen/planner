"""§9.2: отчёт по сохранённым метаданным без физических расчётов."""

import pytest

from mission_planner.domain import (ConstraintSpec, DynamicConstraintFeedback, EngineProfile,
    ExperimentIntent, Goals, MissionProject, PlanEvaluation, RoutineDefinition, ScenarioSnapshot,
    ScheduleCandidate, TwinRunResult, Violation)
from mission_planner.domain.constraint_coverage import coverage_report
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError


def fixture():
    """Пустые метаданные; выставленный fixture check_level не запускает twin."""
    rule = ConstraintSpec(name="duration-rule", kind="hard", expression={"kind": "formula", "source": "duration > 0"},
                          owner="engineer", evidence_refs=["requirement:duration"], approval_state="released")
    scenario = ScenarioSnapshot(frame="ICRF", name="original", scenario="antennaarray", epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="profile"),
        config={"constraints": [rule.to_dict()]})
    project = MissionProject(name="coverage")
    project.add_item(scenario)
    plan = ScheduleCandidate(name="plan", scenario=scenario.clone(), goals=Goals(name="goals"),
                             status="FEASIBLE", diagnostics={"check_level": "dynamics"})
    plan.checked_hash = schedule_hash(plan)
    return project, scenario, rule, plan


def test_libraries_remain_inactive_and_incomplete_routines_are_reported():
    project, scenario, _, _ = fixture()
    project.add_item(ConstraintSpec(name="draft", kind="hard", expression={"kind": "formula", "source": "False"}))
    project.add_item(RoutineDefinition(name="slew", kind="slew", preconditions=["missing-rule"]))
    report = coverage_report(project, object_name=scenario.name)
    assert report.counts["without_owner"] == report.counts["without_evidence"] == 1
    assert report.items["inactive_constraints"][0]["name"] == "draft"
    assert report.items["incomplete_routines"][0] == {
        "name": "slew", "missing": ["effects"], "unresolved_preconditions": ["missing-rule"]}
    assert report.counts["revalidation_required"] == 1


def test_changed_configuration_and_stale_checked_hash_require_revalidation():
    project, scenario, _, plan = fixture()
    project.add_item(plan)
    assert coverage_report(project, object_name=scenario.name).counts["revalidation_required"] == 0
    changed = scenario.clone(); changed.name = "changed"
    changed.config = {**changed.config, "mechanics_revision": 2}
    project.add_item(changed)
    assert coverage_report(project, object_name=changed.name).counts["revalidation_required"] == 1
    # Даже тот же config не спасает свидетельство с изменённым входом плана.
    project.get_item(plan.name).checked_hash = "stale"
    assert coverage_report(project, object_name=scenario.name).counts["revalidation_required"] == 1


def test_structural_check_is_not_dynamic_evidence():
    project, scenario, _, plan = fixture()
    plan.diagnostics = {"check_level": "structure"}
    project.add_item(plan)
    report = coverage_report(project, object_name=scenario.name)
    assert report.counts["validation_evidence"] == 0 and report.counts["revalidation_required"] == 1


def routine_fixture():
    """Метаданные двух необязательных целей; модель или solver не вызываются."""
    from mission_planner.domain import Action, ObservationGoal
    project, scenario, _, plan = fixture()
    rule = ConstraintSpec(name="routine-start", kind="hard", units={"start": "s"},
        expression={"kind": "formula", "source": "start < 5"})
    for name in ("first", "second"):
        plan.goals.add(ObservationGoal(name=name, kind="observe", target_id="source", duration_s=1.,
            optional=True, parameters={"routine_preconditions": [rule.to_dict()]}))
    plan.actions = [Action(name="activity", goal_id="first", kind="observe", target_id="source", start_s=1., duration_s=1.)]
    plan.checked_hash = schedule_hash(plan)
    project.add_item(plan); project.add_item(rule)
    return project, scenario, rule, plan


def test_routine_conditions_are_active_and_skipped_optional_goal_is_not_validated():
    project, _, _, plan = routine_fixture()
    report = coverage_report(project, object_name=plan.name)
    assert report.counts["inactive_constraints"] == 0
    assert report.counts["without_owner"] == 2
    assert report.counts["revalidation_required"] == 1
    assert "goals[second]" in report.items["revalidation_required"][0]["reference"]
    assert report.counts["validation_evidence"] == 1


def test_same_rule_for_another_goal_does_not_confirm_selected_intent():
    project, scenario, _, plan = routine_fixture()
    intent = ExperimentIntent(name="another-intent", scenario=scenario.clone(), goals=Goals(name="goals"))
    goal = plan.goals.get("first").clone(); goal.name = "new-goal"
    intent.goals.add(goal); project.add_item(intent)
    report = coverage_report(project, object_name=intent.name)
    assert report.counts["revalidation_required"] == 1
    assert "goals[new-goal]" in report.items["revalidation_required"][0]["reference"]


def test_unloaded_routine_parameters_make_evidence_incomplete_without_hydration():
    from mission_planner.domain import ArtifactRef
    project, _, _, plan = routine_fixture()
    stored = project.get_item(plan.name)
    stored.goals.get("first").payload_refs = {"parameters": ArtifactRef(name="not-loaded",
        relative_path="objects/not-present", sha256="0" * 64, size_bytes=10)}
    stored.checked_hash = schedule_hash(stored)
    report = coverage_report(project, object_name=plan.name)
    assert report.counts["validation_evidence"] == 0
    assert any("goals[first].parameters" in row["fields"] for row in report.items["unavailable_payloads"])


def test_l3_failure_requires_explicit_active_formalization():
    project, scenario, rule, plan = fixture()
    feedback = DynamicConstraintFeedback(name="feedback", violations=[
        Violation(name="failed", code="DRIVE_LIMIT", message="Limit", activity_ids=["scan-1"])])
    execution = TwinRunResult(name="execution", schedule=plan.clone(), success=False, feedback=feedback)
    project.add_item(execution)
    assert coverage_report(project, object_name=scenario.name).counts["unformalized_violations"] == 1
    assert coverage_report(project, object_name=scenario.name).counts["revalidation_required"] == 1
    # Неподключённая библиотечная запись не скрывает отказ.
    rule.violation_codes = ["DRIVE_LIMIT"]
    project.add_item(rule)
    assert coverage_report(project, object_name=scenario.name).counts["unformalized_violations"] == 1
    # Новое правило активно только в новой версии конфигурации и её исполнении.
    revised = scenario.clone(); revised.name = "formalized"
    revised.config = {"constraints": [rule.to_dict()]}
    project.add_item(revised)
    new_execution = execution.clone(); new_execution.name = "new-execution"
    new_execution.schedule.scenario = revised.clone()
    project.add_item(new_execution)
    report = coverage_report(project, object_name=revised.name)
    assert report.counts["unformalized_violations"] == 0
    assert report.counts["revalidation_required"] == 1


def test_success_of_another_schedule_cannot_confirm_selected_constraints():
    project, scenario, _, plan = fixture()
    plan.diagnostics = {"check_level": "structure"}
    other = plan.clone(); other.scenario.horizon_s = 11.
    twin = TwinRunResult(name="wrong-execution", schedule=other, success=True,
                         feedback=DynamicConstraintFeedback(name="empty"))
    result = PlanEvaluation(name="inconsistent", schedule=plan, feasible=True, twin=twin)
    project.add_item(result)
    report = coverage_report(project, object_name=scenario.name)
    assert report.counts["invalid_evidence"] == 1
    assert report.counts["validation_evidence"] == 0 and report.counts["revalidation_required"] == 1


def test_pages_count_all_rows_and_never_load_artifacts():
    from mission_planner.domain import ArtifactRef
    project, scenario, _, plan = fixture()
    for i in range(5):
        project.add_item(ConstraintSpec(name=f"rule-{i}", kind="soft", expression={}))
    plan.payload_refs = {"state_trace": ArtifactRef(name="absent", relative_path="objects/not-here",
        sha256="0" * 64, size_bytes=10)}
    project.add_item(plan)
    report = coverage_report(project, object_name=scenario.name, page_size=2, offset=2)
    assert report.counts["inactive_constraints"] == 5
    assert [row["name"] for row in report.items["inactive_constraints"]] == ["rule-2", "rule-3"]
    assert report.counts["validation_evidence"] == 1
    assert all(len(rows) <= 2 for rows in report.items.values())


def test_other_plan_does_not_validate_selected_plan_and_nested_rules_are_visible():
    from mission_planner.domain import Action, BlockPlacement, PlanNode
    project, scenario, rule, plan = fixture()
    project.add_item(plan)
    edited = plan.clone(); edited.name = "edited"; edited.status = "DRAFT"; edited.checked_hash = None
    edited.actions = [Action(name="extra", goal_id="goal", target_id="source", kind="observe", start_s=1., duration_s=1.)]
    child = PlanNode(name="child", level="routine", constraints=[rule.clone()])
    node = PlanNode(name="block", level="block", children=[child])
    edited.blocks = [BlockPlacement(name="placement", node=node, start_s=0., action_map={}, goal_map={})]
    project.add_item(edited)
    report = coverage_report(project, object_name=edited.name)
    assert report.counts["revalidation_required"] == 2
    assert report.counts["validation_evidence"] == 0
    assert any("children[0]" in row["reference"] for row in report.items["revalidation_required"])


def test_unloaded_violations_cannot_be_used_as_an_empty_success_list():
    from mission_planner.domain import ArtifactRef
    project, scenario, _, plan = fixture()
    plan.payload_refs = {"violations": ArtifactRef(name="absent", relative_path="objects/not-read",
        sha256="0" * 64, size_bytes=10)}
    project.add_item(plan)
    report = coverage_report(project, object_name=scenario.name)
    assert report.counts["validation_evidence"] == 0
    assert report.counts["revalidation_required"] == report.counts["unavailable_payloads"] == 1


def test_checker_rejection_is_not_described_as_simulator_failure():
    project, scenario, _, plan = fixture()
    plan.status = "INFEASIBLE"; plan.checked_hash = None
    plan.violations = [Violation(name="invalid", code="RESOURCE_OVERLAP", message="Overlap")]
    project.add_item(plan)
    report = coverage_report(project, object_name=scenario.name)
    assert report.items["unformalized_violations"][0]["source"] == "checker"


@pytest.mark.parametrize("options", [{"offset": -1}, {"page_size": 201}, {"offset": True}])
def test_invalid_page_is_rejected(options):
    with pytest.raises(PlannerError, match="COVERAGE_PAGE_INVALID"):
        coverage_report(MissionProject(name="empty"), **options)


def test_public_msb_operation_is_read_only_and_catalogued():
    from mission_planner.app.manipulator import MissionPlanner
    project, scenario, _, _ = fixture()
    planner = MissionPlanner(project)
    before = project.fingerprint()
    report = planner.constraint_coverage(project, object_name=scenario.name)
    assert report.counts["revalidation_required"] == 1
    assert project.fingerprint() == before
    assert "constraint_coverage" in planner.get_catalogue()["operations"]


def test_http_report_requires_login_and_is_available_to_viewer(tmp_path):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("admin", "password-for-test-only", "admin", bootstrap=True)
    app.state.auth.create_user("reader", "password-for-viewer-only", "viewer")
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    saved = store.create("coverage")
    _, scenario, _, _ = fixture()
    saved.add_item(scenario); store.save(saved.name, saved)
    before = store.open(saved.name).fingerprint()
    url = "/api/projects/coverage/constraint-coverage?object_name=original"
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        login = client.post("/api/session/login", json={"username": "reader", "password": "password-for-viewer-only"})
        assert login.status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.json()["counts"]["revalidation_required"] == 1
        assert client.get(url + "&page_size=201").status_code == 400
        assert client.get("/static/constraint_coverage.js").status_code == 200
    assert store.open(saved.name).fingerprint() == before
