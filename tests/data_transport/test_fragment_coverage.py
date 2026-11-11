"""Аналитические границы готовности при частичных и дублирующих путях."""

from mission_planner.physics.data_transport.coverage import complete_receipt_time, received_intervals


def row(left, right, arrival_start, arrival_end, *, end=2.0):
    return {
        "start_s": 0.0,
        "end_s": end,
        "received_start_s": arrival_start,
        "received_end_s": arrival_end,
        "fragment_start": left,
        "fragment_end": right,
    }


def test_two_identical_halves_do_not_replace_the_missing_half():
    first = [row(0.0, 0.5, 1.0, 3.0), row(0.0, 0.5, 2.0, 4.0)]
    assert complete_receipt_time(first, start_s=0.0, end_s=2.0) is None
    assert received_intervals(first, start_s=0.0, end_s=2.0, as_of_s=10.0) == []
    complete = [*first, row(0.5, 1.0, 3.0, 5.0)]
    assert complete_receipt_time(complete, start_s=0.0, end_s=2.0) == 5.0
    assert received_intervals(complete, start_s=0.0, end_s=2.0, as_of_s=4.0) == [[0.0, 1.0]]


def test_crossing_affine_clocks_choose_earliest_available_path_for_each_piece():
    rows = [row(0.0, 1.0, 4.0, 8.0, end=4.0), row(0.0, 1.0, 6.0, 7.0, end=4.0)]
    assert complete_receipt_time(rows, start_s=0.0, end_s=4.0) == 7.0
    assert received_intervals(rows, start_s=0.0, end_s=4.0, as_of_s=6.5) == [[0.0, 2.5]]
