"""Иерархия: immutable содержимое, GDS repair и причинно защищённое прошлое."""

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (Action, BlockContract, ConstraintSpec, DynamicConstraintFeedback, Goals,
                                   MissionProject, PlanNode, ScheduleCandidate, TimeWindow)
from mission_planner.domain.hierarchy import (block_violations, configuration_hash, edit_node, expand_node,
                                            flatten_node, fork_node, node_hash, reference_node, validate_node)
from mission_planner.domain.plans import (advance_horizon, edit_schedule, freeze_selection, insert_block,
                                        move_block, require_checked)
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.antenna.antennaarray import demo_intent


@pytest.fixture
def source():
    intent = demo_intent(scan_count=2)
    return GdsScheduler(physical_checks=False).plan(intent)


def frozen(source):
    contract = BlockContract(name="contract", start_windows=[TimeWindow(name="placement", start_s=0., end_s=180.)],
                             validated_config_hashes=[configuration_hash(source.scenario)],
                             duration={"nominal": 160., "quantiles": {}}, pre_state_envelope={"test_value": [1., 2.]})
    return freeze_selection(source, [a.name for a in source.actions], name="two-scans", contract=contract)


def empty(source):
    return ScheduleCandidate(name="empty", scenario=source.scenario.clone(), goals=Goals(name="goals"))


def test_frozen_translation_and_real_gds_repair(source):
    block = frozen(source)
    original = block.to_dict()
    placed = insert_block(empty(source), block, 20., {"test_value": 1.5}, name="placed")
    assert placed.status == "DRAFT" and len(placed.goals.get_items()) == 2
    checked = check_schedule(placed)
    assert checked.status == "FEASIBLE", checked.violations
    moved = move_block(checked, block.name, 40., {"test_value": 1.5}, name="moved")
    assert moved.blocks[0].node.to_dict() == original == block.to_dict()
    assert [a.start_s - b.start_s for a, b in zip(moved.actions, checked.actions)] == [20., 20.]
    repaired = GdsScheduler(physical_checks=False).repair(moved, DynamicConstraintFeedback(name="feedback"))
    assert repaired.status == "FEASIBLE", [v.to_dict() for v in repaired.violations]
    assert [a.to_dict() for a in repaired.actions] == [a.to_dict() for a in moved.actions]
    assert repaired.blocks == moved.blocks
    require_checked(repaired)
    with pytest.raises(PlannerError, match="LOCKED_PLAN"):
        edit_schedule(repaired, [{"action_id": repaired.actions[0].name, "patch": {"start_s": 45.}}], name="bad")
    tampered = repaired.clone()
    tampered.actions[0].parameters["fake"] = True
    assert "BLOCK_CONTENT_CHANGED" in {v.code for v in block_violations(tampered)}
    with pytest.raises(PlannerError, match="BLOCK_PRECONDITION_UNSATISFIED"):
        move_block(repaired, block.name, 40., {"test_value": 5.}, name="bad")


def test_reference_fork_parameters_and_roundtrip(source):
    block = frozen(source)
    reference = reference_node(block, name="reference")
    validate_node(reference)
    reference.actions[0].duration_s += 1
    with pytest.raises(PlannerError, match="REFERENCE_CHANGED"):
        validate_node(reference)
    path = f"actions/{block.actions[0].name}/duration_s"
    fork = fork_node(block, name="tune", mode="PARAMETERIZED", allowed_parameters=[path],
                     parameter_bounds={path: {"minimum": 20., "maximum": 30.}})
    changed = edit_node(fork, [{"path": path, "value": 30.}], name="changed")
    assert changed.actions[0].duration_s == 30. and changed.contract is None
    assert block.actions[0].duration_s == 25.
    with pytest.raises(PlannerError, match="BLOCK_PARAMETER_BOUNDS"):
        edit_node(fork, [{"path": path, "value": 31.}], name="bad")
    with pytest.raises(PlannerError, match="BLOCK_PARAMETER"):
        edit_node(fork, [{"path": path.replace("duration_s", "target_id"), "value": "other"}], name="bad")
    project = MissionProject(name="hierarchy")
    project.add_item(reference_node(block, name="ref-ok"))
    restored = MissionProject.from_dict(project.to_dict())
    assert restored == project and isinstance(restored.get_item("ref-ok").actions[0], Action)


def test_hierarchy_offsets_bounds_constraints_and_expansion(source):
    action = source.actions[0].clone()
    action.start_s = 5.
    leaf = PlanNode(name="observe", level="routine", offset_s=10., actions=[action],
                    bounds=[TimeWindow(name="bound", start_s=0., end_s=60.)])
    node = PlanNode(name="session", level="session", children=[leaf], mode="EXPANDABLE", expansion_allowed=False)
    assert flatten_node(node)[0].start_s == 15.
    assert validate_node(node) == 40.
    with pytest.raises(PlannerError, match="BLOCK_EXPANSION_FORBIDDEN"):
        expand_node(node, name="expanded")
    node.expansion_allowed = True
    assert expand_node(node, name="expanded").mode == "FREE"
    node.children[0].offset_s = 40.
    with pytest.raises(PlannerError, match="BLOCK_BOUNDS"):
        validate_node(node)
    node.children[0].offset_s = 10.
    node.constraints = [ConstraintSpec(name="local", kind="hard",
                                       expression={"kind": "formula", "source": "duration <= 20"})]
    with pytest.raises(PlannerError, match="BLOCK_CONSTRAINT"):
        validate_node(node)


def test_rolling_preserves_in_progress_prefix_and_rejects_retroactive_changes(source):
    first, second = source.actions
    rolling = advance_horizon(source, first.start_s + 5., name="rolling")
    assert rolling.actions[0].locked and rolling.status == "DRAFT"
    with pytest.raises(PlannerError, match="LOCKED_PLAN"):
        edit_schedule(rolling, [{"action_id": second.name, "patch": {"start_s": 0.}}], name="bad")
    repaired = GdsScheduler(physical_checks=False).repair(rolling, DynamicConstraintFeedback(name="none"))
    assert repaired.status == "FEASIBLE", repaired.violations
    assert repaired.actions[0].to_dict() == rolling.actions[0].to_dict()
    assert repaired.actions[1].start_s >= rolling.scenario.config["past_until_s"]
    with pytest.raises(PlannerError, match="LOCKED_PLAN"):
        GdsScheduler(physical_checks=False).repair(rolling,
            DynamicConstraintFeedback(name="changed", realized_durations={first.goal_id: 100.}))


def test_msb_hierarchy_operations_and_atomic_duplicate(source):
    project = MissionProject(name="ops")
    project.add_item(source)
    target = empty(source)
    project.add_item(target)
    planner = MissionPlanner(project)
    block = planner.freeze(source, name="block", action_ids=[a.name for a in source.actions],
                           contract=frozen(source).contract.to_dict())
    reference = planner.reference_block(block)
    inserted = planner.insert_block(target, block_name=reference.name, placement_id="run-1",
                                    start_s=20., state={"test_value": 1.5})
    assert not block_violations(inserted)
    assert node_hash(inserted.blocks[0].node) == node_hash(reference)
    rejected = planner.insert_block(inserted, block_name=reference.name, placement_id="run-1", start_s=20.,
                                    state={"test_value": 1.5}, raise_on_error=False)
    assert not rejected.ok and "BLOCK_DUPLICATE" in rejected.error
    assert len(inserted.actions) == 2
    assert {"freeze", "insert_block", "fork_block", "advance_horizon"} <= set(planner.get_catalogue()["operations"])


def test_nested_frozen_stays_protected_under_free_parent(source):
    block = frozen(source)
    parent = PlanNode(name="free-session", level="session", children=[block])
    placed = insert_block(empty(source), parent, 20., {}, name="placed", recheck=True)
    assert all(a.locked for a in placed.actions)
    assert not block_violations(placed)
    placed.actions[0].duration_s += 1.
    assert "BLOCK_CONTENT_CHANGED" in {v.code for v in block_violations(placed)}
    changed = block.to_dict() | {"mode": "FREE"}
    with pytest.raises(PlannerError, match="BLOCK_IMMUTABLE"):
        edit_node(parent, [{"path": "children", "value": [changed]}], name="bad")


@pytest.mark.parametrize("scenario", ["spacecraft", "svlbi", "antennaarray"])
def test_nested_goal_links_use_scenario_contract_without_rewriting_arbitrary_strings(source, scenario):
    """Структурная проверка ссылок; физическая конфигурация здесь не исполняется."""
    from mission_planner.domain.hierarchy import realized_node

    from mission_planner.scenarios.goal_references import goal_reference_fields
    source.scenario.scenario = scenario
    source.scenario.goal_reference_fields = goal_reference_fields(scenario)
    first, second = (a.clone() for a in source.actions)
    first.parameters.update(transition_to=second.goal_id, hold_for="external-goal",
                            catalogue_id=second.goal_id, note={"transition_to": second.goal_id})
    second.parameters.update(hold_for=first.goal_id, calibration_goal_id=first.goal_id)
    child = PlanNode(name="routine", level="routine", mode="EXPANDABLE", actions=[second])
    block = PlanNode(name="links", level="block", actions=[first], children=[child])
    original = block.to_dict()
    placed = insert_block(empty(source), block, 0., {}, name="placed", recheck=True)
    mapped_first, mapped_second = placed.actions
    expected_second = "links:" + second.goal_id if scenario != "antennaarray" else second.goal_id
    assert mapped_first.parameters["transition_to"] == expected_second
    assert mapped_first.parameters["hold_for"] == "external-goal"
    assert mapped_first.parameters["catalogue_id"] == second.goal_id
    assert mapped_first.parameters["note"]["transition_to"] == second.goal_id
    expected_first = "links:" + first.goal_id if scenario != "antennaarray" else first.goal_id
    assert mapped_second.parameters["calibration_goal_id"] == expected_first
    assert placed.goals.get(mapped_first.goal_id).parameters == mapped_first.parameters
    assert not block_violations(placed)
    local = realized_node(placed.blocks[0], {a.name: a for a in placed.actions}, scenario=source.scenario)
    assert local.actions[0].parameters == first.parameters
    assert block.to_dict() == original == placed.blocks[0].node.to_dict()
    # Второе размещение получает собственные ссылки, даже при тех же исходных ID.
    again = insert_block(placed, block, 0., {}, name="again", placement_id="next", recheck=True)
    expected_second = "next:" + second.goal_id if scenario != "antennaarray" else second.goal_id
    assert again.actions[-2].parameters["transition_to"] == expected_second
    assert not block_violations(again)


def test_envelopes_require_actual_boundary_samples(source):
    from mission_planner.domain.hierarchy import block_trace_violations
    block = frozen(source)
    block.contract.post_state_envelope = {"test_value": [1., 2.]}
    block.contract.resource_envelopes = {"test_value": [1., 2.]}
    block.provenance = dict(block.provenance, content_hash=node_hash(block))
    placed = insert_block(empty(source), block, 20., {"test_value": 1.5}, name="placed")
    end = 20. + max(a.get_end_s() for a in block.actions)
    trace = [{"time_s": 20., "test_value": 1.5}, {"time_s": end, "test_value": 1.6}]
    assert not block_trace_violations(placed, trace)
    assert "BLOCK_STATE_UNAVAILABLE" in {v.code for v in block_trace_violations(placed, trace[1:])}
    trace.insert(1, {"time_s": 30., "test_value": 3.})
    assert "BLOCK_ENVELOPE_VIOLATION" in {v.code for v in block_trace_violations(placed, trace)}


def hierarchy_action(source, name, start, *, kind="science_scan"):
    """Синтетическое действие для структурных правил, без физической сертификации."""
    action = source.actions[0].clone()
    action.set({"name": name, "goal_id": name, "kind": kind, "start_s": float(start),
                "duration_s": 25., "locked": False, "block_id": None})
    return action


def hierarchy_contract(source, *, allowed=None, **kwargs):
    """Явный контракт того же сценария; все допуски предоставляет вызывающий тест."""
    return BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.scenario)],
                         allowed_external_transitions=allowed or [], **kwargs)


@pytest.mark.parametrize("depth", range(6))
def test_external_transition_contract_at_every_hierarchy_level(source, depth):
    """Обёртка без собственного контракта не отключает контракт потомка."""
    from mission_planner.domain.hierarchy import LEVELS
    child = PlanNode(name="inner", level=LEVELS[depth], actions=[hierarchy_action(source, "inside", 0)],
                     contract=hierarchy_contract(source, allowed=["science_scan"]))
    for level in reversed(LEVELS[:depth]):
        child.offset_s = 5.
        child = PlanNode(name=level, level=level, children=[child])
    placed = insert_block(empty(source), child, 100., {}, name="placed", recheck=True)
    begin = 100. + depth * 5.
    forbidden = hierarchy_action(source, "outside", begin - 25, kind="service")
    placed.actions = [forbidden, *placed.actions]
    errors = block_violations(placed)
    assert len(errors) == 1 and errors[0].code == "BLOCK_EXTERNAL_TRANSITION"
    assert errors[0].activity_ids == ["outside"]
    assert errors[0].time_range == [begin, begin + 25]
    assert errors[0].observed == [{"action_id": "outside", "kind": "service", "side": "before"}]
    assert errors[0].limit == ["science_scan"]
    assert "inner" in errors[0].message
    forbidden.kind = "science_scan"
    assert not block_violations(placed)


def test_nested_contract_uses_sibling_actions_and_preserves_frozen_version(source):
    """Для ребёнка внешними являются и действия его FREE родителя."""
    child = PlanNode(name="observation", level="routine", offset_s=40., mode="FROZEN",
                     actions=[hierarchy_action(source, "inside", 0)],
                     contract=hierarchy_contract(source, allowed=["science_scan"]))
    child.provenance = {"content_hash": node_hash(child)}
    parent = PlanNode(name="session", level="session", children=[child],
                      actions=[hierarchy_action(source, "before", 10), hierarchy_action(source, "after", 75)],
                      contract=hierarchy_contract(source, allowed=["calibration"]))
    placed = insert_block(empty(source), parent, 100., {}, name="placed")
    placed.actions += [hierarchy_action(source, "outer-before", 50, kind="calibration"),
                       hierarchy_action(source, "outer-after", 220, kind="calibration")]
    original = placed.blocks[0].node.to_dict()
    assert not block_violations(placed)
    sibling = placed.blocks[0].action_map["after"]
    changed = edit_schedule(placed, [{"action_id": sibling, "patch": {"kind": "service"}}], name="edited")
    errors = block_violations(changed)
    assert len(errors) == 1 and errors[0].causal_tags[-1] == "session/observation"
    assert errors[0].observed == [{"action_id": sibling, "kind": "service", "side": "after"}]
    assert changed.blocks[0].node.to_dict() == original
    assert placed.blocks[0].node.to_dict() == original


@pytest.mark.parametrize("side", ["before", "after"])
def test_simultaneous_neighbors_are_all_checked_independent_of_order(source, side):
    """Разрешённый сосед не скрывает запрещённого с той же временной границей."""
    block = PlanNode(name="block", level="block", actions=[hierarchy_action(source, "inside", 0)],
                     contract=hierarchy_contract(source, allowed=["science_scan"]))
    placed = insert_block(empty(source), block, 100., {}, name="placed")
    start = 75 if side == "before" else 125
    placed.actions += [hierarchy_action(source, "allowed", start),
                       hierarchy_action(source, "forbidden", start, kind="service")]
    expected = [{"action_id": "forbidden", "kind": "service", "side": side}]
    assert block_violations(placed)[0].observed == expected
    placed.actions.reverse()
    assert block_violations(placed)[0].observed == expected


def test_free_action_edit_updates_bounds_neighbors_and_post_state_time(source):
    """Checker использует актуальный конец FREE узла, не конец сохранённого шаблона."""
    from mission_planner.domain.hierarchy import block_trace_violations
    block = PlanNode(name="block", level="block", actions=[hierarchy_action(source, "inside", 50)],
                     contract=hierarchy_contract(source, allowed=["science_scan"],
                                                 post_state_envelope={"test_value": [1., 2.]}))
    placed = insert_block(empty(source), block, 100., {}, name="placed")
    action_id = placed.actions[0].name
    changed = edit_schedule(placed, [{"action_id": action_id, "patch": {"start_s": 100.}}], name="earlier")
    changed.blocks[0].node.bounds = [TimeWindow(name="actual-end", start_s=100., end_s=130.)]
    assert not block_violations(changed)
    assert not block_trace_violations(changed, [{"time_s": 125., "test_value": 1.5}])
    errors = block_trace_violations(changed, [{"time_s": 175., "test_value": 1.5}])
    assert len(errors) == 1 and errors[0].code == "BLOCK_STATE_UNAVAILABLE"
    assert errors[0].time_range == [125., 125.]
    changed.actions += [hierarchy_action(source, "actual-next", 130, kind="service"),
                        hierarchy_action(source, "old-next", 180)]
    assert block_violations(changed)[0].activity_ids == ["actual-next"]
    assert placed.actions[0].start_s == 150.  # исходная версия не изменилась


def test_missing_nested_action_map_returns_violation(source):
    """Повреждённая связь не должна давать KeyError вместо диагностики плана."""
    child = PlanNode(name="child", level="routine", actions=[hierarchy_action(source, "inside", 0)],
                     contract=hierarchy_contract(source, allowed=["science_scan"]))
    parent = PlanNode(name="parent", level="block", children=[child])
    placed = insert_block(empty(source), parent, 100., {}, name="placed", recheck=True)
    placed.blocks[0].action_map = {}
    errors = block_violations(placed)
    assert len(errors) == 1 and errors[0].code == "BLOCK_CONTENT_CHANGED"


def test_local_precedence_maximum_gap_after_manual_edit(source):
    """Максимальный разрыв действует в дочернем узле и после изменения FREE действия."""
    rule = ConstraintSpec(name="gap", kind="hard", expression={"kind": "precedence", "before": "first",
        "after": "second", "min_gap_s": 5., "max_gap_s": 10.})
    child = PlanNode(name="child", level="routine", constraints=[rule],
                     actions=[hierarchy_action(source, "first", 0), hierarchy_action(source, "second", 30)])
    parent = PlanNode(name="parent", level="block", children=[child])
    placed = insert_block(empty(source), parent, 100., {}, name="placed", recheck=True)
    second = placed.blocks[0].action_map["child/second"]
    legal = edit_schedule(placed, [{"action_id": second, "patch": {"start_s": 135.}}], name="at-limit")
    assert not block_violations(legal)
    late = edit_schedule(legal, [{"action_id": second, "patch": {"start_s": 140.}}], name="too-late")
    assert "BLOCK_CONSTRAINT" in {v.code for v in check_schedule(late).violations}
    for invalid in (float('nan'), float('inf'), True, None, 4.):
        child.constraints[0].expression['max_gap_s'] = invalid
        with pytest.raises(PlannerError, match="BLOCK_CONSTRAINT_INVALID"):
            validate_node(parent)
