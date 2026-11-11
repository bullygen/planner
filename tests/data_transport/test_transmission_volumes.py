"""Поток линии не равен уникальному объёму записи; неполная трасса неизвестна."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from mission_planner.domain import Action
from mission_planner.plugins.experiment.data_transport.system_transfers import transmission_volumes


def trace(rows, *, channels=("a",)):
    actions = [
        Action(
            name="send-" + channel,
            goal_id="send-" + channel,
            kind="downlink_" + channel,
            target_id="station",
            start_s=2.0,
            duration_s=2.0,
        )
        for channel in channels
    ]
    return SimpleNamespace(
        schedule=SimpleNamespace(actions=actions), feedback=SimpleNamespace(resource_profiles=rows)
    )


def interval(start, end, *, a=10.0, b=None):
    row = {
        "start_s": start,
        "time_s": end,
        "downlink_a_bytes": a,
        "downlink_states": [{"action_id": "send-a", "channels": [{"channel_id": "a"}]}],
    }
    if b is not None:
        row["downlink_b_bytes"] = b
        row["downlink_states"].append({"action_id": "send-b", "channels": [{"channel_id": "b"}]})
    return row


def test_volume_is_per_channel_including_duplicate_copies_and_zero_flow():
    execution = trace(
        [interval(2.0, 3.0, a=20.0, b=20.0), interval(3.0, 4.0, a=0.0, b=0.0)], channels=("a", "b")
    )
    assert transmission_volumes(execution) == {"send-a": 20.0, "send-b": 20.0}
    assert transmission_volumes(trace([interval(2.0, 4.0, a=0.0)])) == {"send-a": 0.0}


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [interval(2.0, 3.0)],
        [interval(2.0, 3.0), interval(3.5, 4.0)],
        [interval(1.0, 4.0)],
        [interval(2.0, 4.0), interval(2.0, 4.0)],
        [interval(2.0, 3.5), interval(3.0, 4.0)],
        [interval(2.0, 4.0, a=None)],
        [interval(2.0, 4.0, a=float("nan"))],
        [interval(2.0, 4.0, a=-1.0)],
    ],
)
def test_missing_overlapping_or_invalid_trace_does_not_produce_an_amount(rows):
    assert transmission_volumes(trace(rows)) == {"send-a": None}


def test_ambiguous_channel_owner_does_not_attribute_entire_flow_to_both_commands():
    row = interval(2.0, 4.0, a=100.0, b=100.0)
    row["downlink_states"][1]["channels"] = deepcopy(row["downlink_states"][0]["channels"])
    assert transmission_volumes(trace([row], channels=("a", "b"))) == {"send-a": None, "send-b": None}
