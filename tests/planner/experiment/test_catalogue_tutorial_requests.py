"""Public tutorial inputs leave scan placement to the scheduler."""
import runpy
from pathlib import Path

TUTORIALS = Path(__file__).resolve().parents[3] / 'tutorials'


def test_ground_targets_cover_the_session_without_assigned_windows():
    build = runpy.run_path(str(TUTORIALS / 'antenna/09_antenna_recovery.py'))['build_antenna_input']
    intent = build(scan_count=2)
    assert len(intent.goals.get_items()) == 2
    assert all(not goal.windows for goal in intent.goals.get_items())


def test_two_receiver_program_declares_exposures_without_assigned_starts():
    build = runpy.run_path(str(TUTORIALS / 'antenna/19_instruments.py'))['build_goals']
    observations = build(count=2)
    assert [row['instrument_ids'] for row in observations] == [['receiver_a', 'receiver_b']] * 2
    assert all('window_s' not in row for row in observations)
