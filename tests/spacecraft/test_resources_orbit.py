"""Независимые физические балансы и интерполяция орбиты около импульсов."""

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.plugins.twin.spacecraft import _resource_core as core
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import FormatterComponentPowerModel
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import unique_downlink_rate


def test_battery_charge_energy_balance_and_curtailment():
    """Без потерь 28 W за час на 28 V расходуют ровно 1 Ah; surplus шунтируется."""
    state = core.battery_step(60, 70, 28, 1, 1, 0, 28, 3600)
    assert state["charge_ah"] == pytest.approx(59)
    lossy = core.battery_step(60, 70, 28, .9, .8, 0, 28, 3600)
    assert lossy["charge_ah"] == pytest.approx(58.75)
    capped = core.battery_step(70, 70, 28, .9, .8, 28, 0, 3600)
    assert capped["charge_ah"] == 70
    assert capped["curtailed_energy_j"] == pytest.approx(28 * 3600)
    # Отрицательный заряд сохраняется как нарушение, не обрезается до безопасного нуля.
    assert core.battery_step(0, 70, 28, 1, 1, 0, 28, 3600)["charge_ah"] == -1


def test_thermal_energy_and_radiative_equilibrium():
    """CΔT=QΔt при epsilon=0 и стационарный Stefan–Boltzmann equilibrium."""
    assert core.thermal_step(300, 10, 100, 0, 1, 3, 100, 1e-8, 10) == pytest.approx(310)
    sigma, temperature, sink = 5.670374419e-8, 300., 3.
    heat = .8 * sigma * 2 * (temperature**4 - sink**4)
    assert core.thermal_step(temperature, heat, 1000, .8, 2, sink, 1000, 1e-8, 20) == pytest.approx(temperature)
    coarse = core.thermal_step(350, heat, 1000, .8, 2, sink, 1000, 1e-6, 20)
    fine = core.thermal_step(350, heat, 1000, .8, 2, sink, 1000, 1e-9, 1)
    assert coarse == pytest.approx(fine, abs=2e-6)


def test_formatter_rates_and_authoritative_power():
    """Агрегаты не заменяются суммой режимов; IQ удваивает реальные компоненты."""
    model = FormatterComponentPowerModel({})
    for bands, expected in ((["GP2"], 640), (["GP3"], 1248), (["GP4"], 1248), (["GP5"], 1248), (["GP2", "GP4", "GP5"], 3060), (["GP3", "GP4", "GP5"], 3624)):
        assert model.power(bands)["power_w"] == expected
    with pytest.raises(PlannerError, match="INPUT_MISSING"):
        model.power(["GP2", "GP3"])
    real = {"sample_rate_hz": 4e9, "bits_per_sample": 2, "streams": 2,
            "representation": "real", "group_fractions": [.5, .5]}
    np.testing.assert_equal(recording_rates([real], 2), [1e9, 1e9])
    np.testing.assert_equal(recording_rates([real | {"representation": "iq"}], 2), [2e9, 2e9])
    assert unique_downlink_rate([600e6, 600e6], "independent") == 150e6
    assert unique_downlink_rate([600e6, 600e6], "duplicate") == 75e6
    # Отдельная группа переполняется даже при достаточном общем свободном объёме.
    assert core.storage_step([0, 0], [10, 100], [2, 0], [0, 0], 6)["overflow"]


def test_orbit_impulse_is_not_smoothed(tmp_path):
    """Одинаковая position при t=10, скорость скачком 1→2 km/s; Hermite по обе стороны."""
    path = tmp_path / "orbit.txt"
    path.write_text("CENTER_NAME = EARTH\nREF_FRAME = EME2000\nTIME_SYSTEM = UTC\n"
                    "2020-01-01T00:00:00 0 0 0 1 0 0\n"
                    "2020-01-01T00:00:10 10 0 0 1 0 0\n"
                    "2020-01-01T00:00:10 10 0 0 2 0 0\n"
                    "2020-01-01T00:00:20 30 0 0 2 0 0\n")
    orbit = OrbitTable(path, max_gap_s=11)
    assert len(orbit.maneuvers) == 1 and orbit.provenance["duplicate_timestamps"] == 1
    position, velocity = orbit.sample([5, 15])
    np.testing.assert_allclose(np.linalg.norm(position, axis=1), [5000, 20000], atol=1e-5)
    np.testing.assert_allclose(np.linalg.norm(velocity, axis=1), [1000, 2000], atol=1e-5)
    with pytest.raises(PlannerError, match="ORBIT_TIME_OUTSIDE"):
        orbit.sample(-1)
