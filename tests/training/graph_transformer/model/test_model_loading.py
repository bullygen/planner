"""Малый checkpoint без обучения/сценариев: значения, storage, проверки контракта."""

from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import publish_json
from mission_planner.plugins.training.graph_transformer.inference import engine as inference
from mission_planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    FEATURE_SCHEMA,
    NODE_FEATURES,
    STATE_FEATURES,
)
from mission_planner.plugins.training.graph_transformer.model.network import PlannerNetwork
from mission_planner.storage.local_project_store import ProjectStore


@pytest.fixture
def checkpoint(tmp_path):
    """Около 40 тысяч параметров; checkpoint записывается без optimizer/train."""
    store = ProjectStore(tmp_path / "data")
    planner = SimpleNamespace(artifact_store=store, project=store.create("loading"), run_directory=tmp_path / "run")
    architecture = {"hidden_size": 32, "layers": 1, "attention_heads": 1, "feedforward_size": 32, "dropout": 0.}
    model = PlannerNetwork(architecture, ["goal", "global"], ["fixture_metric"]).eval()
    state = model.state_dict()

    def publish(change=None, contract_change=None):
        saved = {key: value.clone() for key, value in state.items()}
        if change:
            change(saved)
        path = tmp_path / "weights.pt"
        torch.save({"model": saved}, path)
        weights = store.put_artifact_file(planner.project.name, path, role="model-weights")
        from training.graph_transformer.model.test_model_contract import complete_contract
        contract = complete_contract(weights_sha256=weights.sha256, architecture=architecture,
                                     parameter_count=sum(value.numel() for value in model.parameters()))
        if contract_change:
            contract_change(contract)
        reference = publish_json(planner, "model-contract", contract)
        return SimpleNamespace(contract=contract, artifacts=[weights, reference])

    return planner, model, publish


def test_loading_preserves_outputs_without_second_cpu_model(checkpoint, monkeypatch):
    planner, original, publish = checkpoint
    entry = publish()
    constructed, loaded = [], []
    real_constructor, real_load = inference.PlannerNetwork, torch.load

    def construct(*args, **kwargs):
        model = real_constructor(*args, **kwargs)
        constructed.append(next(model.parameters()).device.type)
        return model

    def load(*args, **kwargs):
        assert kwargs["weights_only"] and kwargs["mmap"]
        result = real_load(*args, **kwargs)
        loaded.append(result["model"])
        return result

    monkeypatch.setattr(inference, "PlannerNetwork", construct)
    monkeypatch.setattr(torch, "load", load)
    bundle = inference.ModelBundle(planner, entry)
    assert constructed == ["meta"]
    assert not bundle.model.training
    for name, tensor in bundle.model.state_dict().items():
        assert tensor.untyped_storage().data_ptr() == loaded[0][name].untyped_storage().data_ptr()
        assert torch.equal(tensor, original.state_dict()[name])
    # Два искусственных узла/ребра и один prefix: никаких физических labels.
    graph = {"nodes": torch.zeros(2, len(NODE_FEATURES)), "types": torch.tensor([0, 1]),
             "edges": torch.tensor([[0, 0], [1, 1]]), "edge_features": torch.zeros(2, len(EDGE_FEATURES)),
             "goal_count": 1, "global_node": 1}
    states, actions = torch.zeros(1, 2 * len(STATE_FEATURES)), torch.tensor([], dtype=torch.long)
    with torch.inference_mode():
        expected = original(graph, states, actions)
        actual = bundle.model(graph, states, actions)
    assert expected.keys() == actual.keys()
    assert all(torch.equal(expected[key], actual[key]) for key in expected)


@pytest.mark.parametrize("kind", ["missing", "shape", "dtype", "nonfinite"])
def test_loading_rejects_invalid_tensor_contract(checkpoint, kind):
    planner, _model, publish = checkpoint

    def change(state):
        key = "bos"
        if kind == "missing":
            del state[key]
        elif kind == "shape":
            state[key] = state[key][:1]
        elif kind == "dtype":
            state[key] = state[key].double()
        else:
            state[key][0] = float("nan")

    with pytest.raises(PlannerError, match="MODEL_NONFINITE" if kind == "nonfinite" else "MODEL_STATE_INVALID"):
        inference.ModelBundle(planner, publish(change))


def test_model_budget_rejected_before_mapping_weights(checkpoint, monkeypatch):
    planner, _model, publish = checkpoint
    entry = publish()

    def forbidden(*args, **kwargs):
        pytest.fail("Over-budget checkpoint must not be loaded")

    monkeypatch.setattr(torch, "load", forbidden)
    with pytest.raises(PlannerError, match="MODEL_BUDGET"):
        inference.ModelBundle(planner, entry, max_parameters=1)


@pytest.mark.parametrize('field', ['normalization', 'simulator_requirements', 'final_validation_required'])
def test_invalid_metadata_is_rejected_before_model_construction_or_weights(checkpoint, monkeypatch, field):
    planner, _model, publish = checkpoint
    entry = publish(contract_change=lambda contract: contract.pop(field))
    def forbidden(*args, **kwargs):
        pytest.fail('Invalid metadata must not allocate or load model weights')
    monkeypatch.setattr(inference, 'PlannerNetwork', forbidden)
    monkeypatch.setattr(torch, 'load', forbidden)
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        inference.ModelBundle(planner, entry)
