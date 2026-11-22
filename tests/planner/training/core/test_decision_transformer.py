"""Causal contract of the optional installed L5 provider, independent of scientific acceptance."""
import pytest

dt=pytest.importorskip('aps_decision_transformer')


def test_action_prediction_cannot_read_current_or_future_actions():
    import torch
    with torch.random.fork_rng(devices=[]),torch.inference_mode():
        torch.manual_seed(7)
        model=dt.network().eval()
        states=[[v]*len(dt.FEATURES) for v in (0.,.1,.2)]
        baseline=dt.logits(model,states,[0,1,2],.35)
        changed=dt.logits(model,[states[0],states[1],[1.]*len(dt.FEATURES)],[0,4,0],.35)
        assert torch.equal(baseline[:2],changed[:2])
        contrast=dt.logits(model,states,[0,1,2],-1.)
        assert not torch.allclose(contrast[0].softmax(0),baseline[0].softmax(0))
