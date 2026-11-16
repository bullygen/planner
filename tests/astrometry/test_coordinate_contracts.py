"""Явный frame каталога проверяется до native сетки, геометрии и плотных массивов."""

from types import SimpleNamespace

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import az_el
from mission_planner.physics.astrometry.geometry import source_coordinates
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from mission_planner.plugins.twin.antenna.antennaarray import antenna_trace


def source(**changes):
    return dict(source_id="fixture", frame="ICRF", ra_rad=0., dec_rad=0.) | changes


@pytest.mark.parametrize("frame", [None, "ICRS", "GCRS", "ITRS", "Galactic"])
def test_unknown_frame_is_not_treated_as_icrf(frame):
    target = source()
    if frame is None:
        target.pop("frame")
    else:
        target["frame"] = frame
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        source_coordinates(target)
    # Пустые station dictionaries подтверждают отказ до Earth transform.
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        az_el(target, {}, "2020-01-01T00:00:00Z", 0., (0., 0., 0.))
    # Даже короткое пустое окно не превращает неизвестный frame в valid input.
    table = object.__new__(OrbitTable)
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        table.projected_windows(target, max_mean_projected_baseline_m=1.)


@pytest.mark.parametrize("changes", [{"ra_rad": float("nan")}, {"dec_rad": float("inf")},
                                     {"ra_rad": True}, {"ra_rad": -1.}, {"ra_rad": 2*np.pi},
                                     {"dec_rad": 2.}, {"ra_rad": "0"}])
def test_catalogue_requires_numeric_radian_coordinates(changes):
    target = source() | changes
    with pytest.raises(PlannerError, match="COORDINATES_INVALID"):
        source_coordinates(target)


def test_known_icrf_geometry_preserves_analytic_direction_and_angles():
    target = source()
    np.testing.assert_array_equal(unit_direction(*source_coordinates(target)), [1., 0., 0.])
    a = {"ecef_m": [6378137., 0., 0.]}
    args = "2020-01-01T00:00:00Z", 0., (0., 0., 0.)
    azimuth, elevation = az_el(target, a, *args)
    assert 0 <= azimuth < 360 and -90 <= elevation <= 90


@pytest.mark.parametrize("scenario_name", ["antennaarray", "spacecraft", "svlbi"])
def test_gds_rejects_unknown_source_frame_before_allocating_problem(scenario_name, monkeypatch):
    import mission_planner.plugins.scheduler.optimization.gds_adapter as adapter
    monkeypatch.setattr(adapter.gds, "Problem", lambda *_: pytest.fail("Native problem must not be allocated"))
    from fixtures.factory import demo
    intent = demo(scenario_name, scan_count=1)
    intent.scenario.config["sources"][0]["frame"] = "GCRS"
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        GdsScheduler().compile(intent)


def test_l3_and_l4_reject_source_before_states_or_science_arrays():
    schedule = SimpleNamespace(scenario=SimpleNamespace(config={"sources": [source() | {"frame": "Galactic"}]}))
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        antenna_trace(schedule)
    schedule.scenario.config["science"] = {"delay_model": {"engine": "ariadna"}}
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        EopObservationEngine().generate(SimpleNamespace(schedule=schedule), seed=1)


def test_svlbi_l4_rejects_frame_before_orbit_interpolation(monkeypatch):
    from mission_planner.plugins.science.svlbi import observation_geometry
    import mission_planner.plugins.scheduler.spacecraft.observation_sequence as sequence
    import mission_planner.plugins.scheduler.spacecraft.interferometry_calibration as calibration
    monkeypatch.setattr(sequence, "sequence_violations", lambda *_, **__: [])
    monkeypatch.setattr(sequence, "execution_dependencies", lambda *_: ([], {}))
    monkeypatch.setattr(calibration, "resolved_sources", lambda _: {"fixture": source(frame="ITRS")})
    from fixtures.interferometry import demo_intent
    scenario = demo_intent(scan_count=1).scenario
    scenario.config["science"] = {"bands": {"GP3": {"frequency_hz": 100e9, "bandwidth_hz": 4e9}}}
    from mission_planner.domain import DynamicConstraintFeedback, Goals, ScheduleCandidate, TwinRunResult
    execution = TwinRunResult(name="frame-check", schedule=ScheduleCandidate(name="empty", scenario=scenario,
        goals=Goals(name="none"), actions=[]), success=True, feedback=DynamicConstraintFeedback(name="none"))
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        observation_geometry(execution, {})


@pytest.mark.parametrize("bad_science", [False, True])
def test_calibration_selection_checks_both_catalogue_frames(bad_science):
    from mission_planner.physics.astrometry.calibration import CalibrationSourceSelector
    bad = source(frame="GCRS")
    with pytest.raises(PlannerError, match="SOURCE_FRAME_UNSUPPORTED"):
        CalibrationSourceSelector().select(bad if bad_science else source(), [source() if bad_science else bad],
            bands=["K"], max_separation_deg=5., minimum_flux_jy={"K": 1.}, minimum_compactness=.9,
            max_fractional_variability=.1, epoch_utc="2020-01-01T00:00:00Z", max_measurement_age_days=1.,
            visibility_check=lambda _: pytest.fail("Visibility must not run for an invalid catalogue frame"))
