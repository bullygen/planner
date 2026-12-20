"""Sparse graph complexity, неизменяемые hard masks и обучаемый hierarchical pointer."""

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from planner.plugins.training.graph_transformer.environment.masks import hard_mask
from planner.plugins.training.graph_transformer.model.graph import (
    STATE_FEATURES,
    build_graph,
    RunningStatistics,
    prefix_state,
)
from planner.plugins.training.graph_transformer.model.network import (
    SMOKE_ARCHITECTURE,
    PlannerNetwork,
    tensor_graph,
    tensor_states,
)
from tests.fixtures.antenna import demo_intent


def test_resource_mutex_uses_linear_incidence_edges():
    """Сто целей на общих антеннах не должны превращаться в clique N²."""
    source = demo_intent(scan_count=100)
    graph = build_graph(source)
    assert len(graph["goal_ids"]) == 100
    assert len(graph["edges"]) < 12 * len(graph["goal_ids"])
    assert len(graph["node_features"]) == 104  # 100 goals, 3 resources, global


def test_hard_mask_blocks_known_unavailability_and_eos():
    """Сеть не может отменить outage, уже выбранное действие или обязательность."""
    source = demo_intent(scan_count=2)
    source.scenario.config["stations"][0]["unavailable"] = [[0., source.scenario.horizon_s]]
    blocked = hard_mask(source, [])
    assert blocked["mask"] == [False, False, False]
    source.scenario.config["stations"][0]["unavailable"] = []
    allowed = hard_mask(source, [])
    assert allowed["mask"][:2] == [True, True]
    assert not allowed["mask"][-1]
    action = allowed["actions"][0]
    second = hard_mask(source, [action])
    assert not second["mask"][0] and second["mask"][1]
    terminal = hard_mask(source, [action, second["actions"][1]])
    assert terminal["mask"] == [False, False, True]


def test_teacher_forcing_learns_and_masks_have_finite_gradients():
    """Полная episode последовательность учится; запрещённые группы имеют p=0."""
    torch.set_num_threads(2)
    torch.manual_seed(13)
    source = demo_intent(scan_count=2)
    # Разные группы упражняют all-masked group branch на terminal prefix.
    source.goals.get_items()[1].kind = "second_science_scan"
    graph = build_graph(source)
    first = hard_mask(source, [])
    prefix = [first["actions"][0]]
    second = hard_mask(source, prefix)
    states = [prefix_state(source, []), prefix_state(source, prefix)]
    prefix.append(second["actions"][1])
    states.append(prefix_state(source, prefix))
    mask = torch.tensor([first["mask"], second["mask"], hard_mask(source, prefix)["mask"]])
    normalization = {}
    for key, rows in (('node', graph['node_features']), ('edge', graph['edge_features']), ('state', states)):
        statistics = RunningStatistics()
        statistics.add(rows)
        normalization[key] = statistics.export()
    vocabulary = sorted(set(graph["node_types"]))
    inputs = tensor_graph(graph, normalization, vocabulary)
    state_inputs = tensor_states(states, normalization)
    model = PlannerNetwork(SMOKE_ARCHITECTURE | {"dropout": 0.}, vocabulary, ["duration_s"])
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    target = torch.tensor([0, 1, 2])
    losses = []
    for _ in range(8):
        output = model(inputs, state_inputs, target[:-1], mask)
        probabilities = output["policy_log_probability"].exp()
        assert torch.all(probabilities[~mask] == 0)
        torch.testing.assert_close(probabilities.sum(dim=1), torch.ones(3))
        loss = torch.nn.functional.nll_loss(output["policy_log_probability"], target)
        losses.append(float(loss.detach()))
        optimizer.zero_grad(); loss.backward()
        assert all(torch.isfinite(p.grad).all() for p in model.parameters() if p.grad is not None)
        optimizer.step()
    assert losses[-1] < losses[0] / 2
    assert np.isfinite(losses).all()


def test_spacecraft_prefix_uses_body_momentum_and_only_past_telemetry():
    """Момент корпуса преобразуется H=Iω, сумма RW не подменяет индивидуальный предел."""
    from planner.domain import Action
    from tests.fixtures.spacecraft import demo_intent as spacecraft_demo
    intent = spacecraft_demo(exposure_s=3, scan_count=1)
    intent.scenario.config["soap_payload"]["spacecraft"]["inertia_tensor"] = [2., 3., 4.]
    goal = intent.goals.get_items()[0]
    prefix = [Action(name="scan", goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                     start_s=0., duration_s=5., resources=["spacecraft"])]
    telemetry = [{"time_s": 4., "ang_x": 2., "ang_y": 6., "ang_z": 12., "rw_1": -2., "rw_2": -4., "rw_x": 100.},
                 {"time_s": 6., "ang_x": 200., "ang_y": 800., "ang_z": 2400.}]
    values = prefix_state(intent, prefix, telemetry)
    assert [values[2 * STATE_FEATURES.index(f"angular_velocity_{i}")] for i in range(3)] == [1., 2., 3.]
    assert values[2 * STATE_FEATURES.index("wheel_momentum_max_nms")] == 4.
