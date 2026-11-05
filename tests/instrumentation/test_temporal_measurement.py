"""Independent integrals and explicit white-noise exposure scaling."""

import math

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.instrumentation.temporal_measurement import piecewise_exposure_mean
from mission_planner.physics.instrumentation.temporal_measurement import white_noise_mean_sigma


def test_average_uses_actual_exposure_and_does_not_fill_observation_gaps():
    source = [(0., 1., 2.), (1., 3., 10.), (3., 5., 2.)]
    assert piecewise_exposure_mean([(0., 4.)], source) == 6.
    assert piecewise_exposure_mean([(0., 1.), (3., 4.)], source) == 2.
    assert piecewise_exposure_mean([(0., 2.), (3., 4.)], source) == pytest.approx(14 / 3)
    assert piecewise_exposure_mean([], source) is None


@pytest.mark.parametrize('source', [[(0., 1., 2.), (2., 4., 2.)], [(0., 4., None)], []])
def test_missing_sampled_signal_is_unknown(source):
    assert piecewise_exposure_mean([(0., 4.)], source) is None


def test_missing_unsampled_signal_does_not_invalidate_known_exposure():
    assert piecewise_exposure_mean([(1., 2.)], [(0., 1., None), (1., 2., 7.)]) == 7.
    assert piecewise_exposure_mean([(0., 1.), (3., 4.)], [(0., 1., 7.), (3., 4., 7.)]) == 7.


@pytest.mark.parametrize('intervals,source', [
    ([(0., 2.), (1., 3.)], [(0., 4., 1.)]),
    ([(0., 1.)], [(0., 2., 1.), (1., 3., 1.)]),
    ([(0., 0.)], []), ([(0., math.inf)], []), ([(False, 1.)], [])])
def test_invalid_or_double_counted_intervals_are_rejected(intervals, source):
    with pytest.raises(PlannerError, match='TEMPORAL_MEASUREMENT_INVALID'):
        piecewise_exposure_mean(intervals, source)


def test_signal_average_does_not_overflow_an_unnecessary_time_integral():
    assert piecewise_exposure_mean([(0., 1e200)], [(0., 1e200, 1e200)]) == 1e200


def test_white_noise_uses_sqrt_exposure_and_an_explicit_noiseless_limit():
    assert white_noise_mean_sigma(4., 2., 8.) == 2.
    assert white_noise_mean_sigma(0., 2., 8.) == 0.
    for args in ((-1., 1., 1.), (1., 0., 1.), (1., 1., -1.), (True, 1., 1.)):
        with pytest.raises(PlannerError, match='TEMPORAL_MEASUREMENT_INVALID'):
            white_noise_mean_sigma(*args)


def test_control_is_checked_before_scanning_source_rows():
    def cancelled():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        piecewise_exposure_mean([(0., 1.)], [(0., 1., 1.)], control_check=cancelled)
