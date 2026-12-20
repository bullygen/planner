"""User reservations have no prescribed experiment, count or year."""
import pytest
from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.dynamics.session_calendar import validate_reserved_windows


def test_arbitrary_reservations_on_one_shared_timeline():
    windows = [{'window_id': str(i), 'start_s': i * 2., 'end_s': i * 2. + .5} for i in range(7)]
    declarations = list(reversed(windows))
    assert validate_reserved_windows({'reserved_windows': declarations}, horizon_s=20.) == windows[::-1]
    assert declarations == windows[::-1]
    assert validate_reserved_windows({}) == []


@pytest.mark.parametrize('windows', [{}, [{'window_id': 'a', 'start_s': True, 'end_s': 2.}],
    [{'window_id': 'a', 'start_s': 0., 'end_s': float('nan')}],
    [{'window_id': 'a', 'start_s': 0., 'end_s': 2.}, {'window_id': 'a', 'start_s': 2., 'end_s': 3.}],
    [{'window_id': 'a', 'start_s': 0., 'end_s': 2.}, {'window_id': 'b', 'start_s': 1., 'end_s': 3.}],
    [{'window_id': 'a', 'start_s': 0., 'end_s': 5.}]])
def test_invalid_time_or_identity_is_rejected(windows):
    with pytest.raises(PlannerError, match='RESERVED_WINDOW_INVALID'):
        validate_reserved_windows({'reserved_windows': windows}, horizon_s=4.)
