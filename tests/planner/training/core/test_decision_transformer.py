"""Causal contract of the optional installed L5 provider, independent of scientific acceptance."""
import json
from pathlib import Path
import runpy

import pytest

dt=pytest.importorskip('aps_decision_transformer')


def test_comparison_checks_saved_models_without_graph_transformer_benchmark(monkeypatch, tmp_path):
    import sys
    from planner import MissionPlanner
    from planner.domain import DataProduct
    from planner.storage.local_project_store import ProjectStore

    store = ProjectStore(tmp_path)
    with MissionPlanner(store.create('comparison'), artifact_store=store) as planner:
        monkeypatch.setitem(sys.modules, 'planner.plugins.training.graph_transformer.evaluation.benchmark', None)
        cases = DataProduct(name='heldout', format_id=dt.CASES, data={'cases': []})
        result = planner.run_task(cases, task=dt.ComparePolicies.TASK, scratch=cases,
                                  adapted=cases, raise_on_error=False)
        assert not result.ok and 'EXTERNAL_MODEL_REQUIRED' in result.error


def test_missing_training_input_names_the_required_packet_object(tmp_path):
    from planner.domain import BenchmarkRun, DatasetManifest, MissionProject
    from planner.errors import PlannerError
    from planner.storage.local_project_store import ProjectStore

    packet = tmp_path / 'partial.json'
    packet.write_text(json.dumps(MissionProject(name='partial').to_dict()))
    source = Path(__file__).resolve().parents[4] / 'tutorials/scenarios/S07/variants.py'
    prepare = runpy.run_path(str(source))['make_variant']
    with pytest.raises(PlannerError, match='training-trajectories') as error:
        prepare(packet=packet, file_refs={})
    assert error.value.code == '1803_INPUTS_REQUIRED'

    store = ProjectStore(tmp_path)
    for dataset_count, comparison_count in ((0, 0), (2, 0), (1, 0), (1, 2)):
        name = f'incomplete-study-{dataset_count}-{comparison_count}'
        project = store.create(name)
        for index in range(dataset_count):
            project.add_item(DatasetManifest(name=f'dataset-{index}', manifest={'dataset_id': str(index)}))
        for index in range(comparison_count):
            project.add_item(BenchmarkRun(name=f'comparison-{index}', model_hash='model', dataset_hash='0'))
        store.save(name, project)
        with pytest.raises(PlannerError, match='проект') as error:
            prepare(source_root=tmp_path, source_project=name)
        assert error.value.code == '1803_INPUTS_REQUIRED'
        count = dataset_count if dataset_count != 1 else comparison_count
        assert f'найдено {count}' in error.value.message and name in error.value.message


def test_action_prediction_cannot_read_current_or_future_actions():
    import torch
    with torch.random.fork_rng(devices=[]),torch.inference_mode():
        torch.manual_seed(7)
        model=dt.network(slot_count=5).eval()
        states=[[v]*len(dt.FEATURES) for v in (0.,.1,.2)]
        baseline=dt.logits(model,states,[0,1,2],.35)
        changed=dt.logits(model,[states[0],states[1],[1.]*len(dt.FEATURES)],[0,4,0],.35)
        assert torch.equal(baseline[:2],changed[:2])
        contrast=dt.logits(model,states,[0,1,2],-1.)
        assert not torch.allclose(contrast[0].softmax(0),baseline[0].softmax(0))
