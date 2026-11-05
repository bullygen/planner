"""UTC/SI границы на трёх OEM строках; native SOAP, сеть и solver не запускаются."""

from importlib.resources import files
from types import SimpleNamespace

import numpy as np
import pytest

from soap_adapter import SoapSimulator
from soap_adapter.payload import load_payload, validate_payload
from mission_planner.domain import EngineProfile, ScenarioSnapshot
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.calibration import calibration_time
from mission_planner.physics.astrometry.geometry import times
from mission_planner.physics.astrometry.geometry import times_array
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.physics.astrometry.time import utc_time
from mission_planner.ports.simulator import SimulationStatus
from mission_planner.scenarios.antenna.antenna_events import antenna_event_offset
from mission_planner.scenarios.spacecraft.spacecraft_sessions import _supported_epoch_offset


@pytest.mark.parametrize("suffix", ["Z", "+00:00"])
def test_accepted_snapshot_time_reaches_geometry_and_event(suffix):
    """Обе записи UTC из доменного контракта обозначают один и тот же instant."""
    epoch = "2020-01-01T00:00:00.123456789" + suffix
    scenario = ScenarioSnapshot(frame="ICRF", name="time-contract", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=2., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classic"))
    expected = "2020-01-01T00:00:01.123456789"
    assert times(scenario.epoch_utc, 1., 0.).utc.isot == expected
    assert times_array(scenario.epoch_utc, [0., 1.], 0.)[1].utc.isot == expected
    assert calibration_time(epoch).utc.isot == epoch.removesuffix(suffix)
    assert antenna_event_offset(scenario, expected + suffix) == 1.


@pytest.mark.parametrize("invalid", ["2020-01-01T00:00:00", "2020-01-01T00:00:00+03:00",
                                     "2020-01-01T00:00:00-00:00", "J2000Z",
                                     "2020-01-01T23:59:60Z", "2020-02-30T00:00:00Z"])
def test_utc_never_guesses_scale_or_normalizes_invalid_date(invalid):
    with pytest.raises(PlannerError, match="TIME_INVALID"):
        utc_time(invalid)


def test_leap_second_is_si_time_in_geometry_and_antenna_events():
    epoch = "2016-12-31T23:59:59+00:00"
    reference = times_array(epoch, [0., 1., 2.], 0.)
    assert list(reference.utc.isot) == ["2016-12-31T23:59:59.000000000",
                                       "2016-12-31T23:59:60.000000000", "2017-01-01T00:00:00.000000000"]
    assert antenna_event_offset(SimpleNamespace(epoch_utc=epoch), "2017-01-01T00:00:00+00:00") == 2.
    assert (utc_time("2017-01-01T00:00:00Z") - utc_time("2016-12-31T23:59:60Z")).sec == pytest.approx(1.)


def test_orbit_and_fixed_sessions_accept_the_same_utc_spellings(tmp_path):
    path = tmp_path / "three-rows.oem"
    path.write_text("CENTER_NAME = EARTH\nREF_FRAME = EME2000\nTIME_SYSTEM = UTC\n" +
                    "\n".join(f"2020-01-01T00:00:{t:02d} 7000 0 0 0 0 0" for t in (0, 10, 20)))
    orbit = OrbitTable(path, max_gap_s=11.)
    np.testing.assert_allclose(orbit.offsets("2020-01-01T00:00:05+00:00", [0., 2.]), [5., 7.], atol=1e-8)
    mission = SimpleNamespace(epoch_utc="2020-01-01T00:00:00+00:00", horizon_s=20.)
    source = SimpleNamespace(epoch_utc="2020-01-01T00:00:05Z", horizon_s=5.)
    assert _supported_epoch_offset(mission, source) == pytest.approx(5.)
    mission.epoch_utc, mission.horizon_s = "2016-12-31T23:59:59+00:00", 2.
    source.epoch_utc = "2017-01-01T00:00:00Z"
    with pytest.raises(PlannerError, match="FIXED_SESSION_TIME_SCALE_UNSUPPORTED"):
        _supported_epoch_offset(mission, source)


def test_mission_calendar_formats_utc_without_running_allocation():
    from mission_planner.plugins.outer.spacecraft.mission import validate_calendar
    scenario = SimpleNamespace(scenario="spacecraft", epoch_utc="2020-01-01T00:00:00+00:00",
                               horizon_s=20., time_quantum_s=1., sandbox=True, config={})
    windows = [{"window_id": "short", "mission_year": 1, "campaign_id": "c", "start_s": 0.,
                "end_s": 10., "quantum_s": 1., "allowed_modes": ["point"]}]
    result = validate_calendar(SimpleNamespace(scenario=scenario, initial_schedule=None), windows)
    assert result[0]["end_utc"] == "2020-01-01T00:00:10.000000000Z"


@pytest.mark.parametrize("duration", [1., 2.])
def test_soap_rejects_leap_second_before_install_or_native_call(tmp_path, monkeypatch, duration):
    """Длительность до самой :60 и пересекающая её дают явный INPUT_INVALID."""
    payload, _ = load_payload(files("soap_adapter").joinpath("examples/spectrr_short.json"))
    payload["simulation"].update(start_time="2016-12-31T23:59:59", interval=duration)
    simulator = SoapSimulator(root=tmp_path, data_root=(tmp_path) / 'data')
    monkeypatch.setattr(simulator, "ensure_ready", lambda **_: pytest.fail("Native preparation must not start"))
    result = simulator.run(payload)
    assert result.status == SimulationStatus.INPUT_INVALID
    assert "LOCAL_TIME_SCALE_UNSUPPORTED" in {issue.code for issue in result.issues}
    payload["simulation"]["start_time"] = "2017-01-01T00:00:00+00:00"
    assert "LOCAL_TIME_SCALE_UNSUPPORTED" not in {issue.code for issue in validate_payload(payload)}
