"""Отображение реальных L3 полей без смешивания каналов и подмены неуспешного trace."""

from types import SimpleNamespace as NS

import pytest

from mission_planner.adapters.web.plots import render_plot
from mission_planner.adapters.web.telemetry import telemetry_series, telemetry_summary
from mission_planner.domain import Violation
from mission_planner.errors import PlannerError


def schedule(rows, scenario="spacecraft"):
    return NS(state_trace=rows, violations=[], scenario=NS(scenario=scenario, epoch_utc="2020-01-01T00:00:00Z", config={}))


@pytest.mark.parametrize("scenario", ["spacecraft", "svlbi", "laboratory"])
def test_extra_rotors_keep_units_and_hard_limits_only_for_spacecraft(scenario):
    """Опасный запас ротора 12 виден; отрицательный момент сам по себе допустим."""
    item = schedule([
        {"time_s": 0, "rw_12": -5, "wheel_12_margin_nms": 2, "rw_x": -1, "wheel_0_margin_nms": -100},
        {"time_s": 1, "rw_12": -8, "wheel_12_margin_nms": -1},
    ], scenario)
    fields = {f["field"]: f for f in telemetry_summary(item)["fields"]}
    rotor, margin = fields["rw_12"], fields["wheel_12_margin_nms"]
    assert rotor["groups"][0]["minimum"] == -8
    assert not rotor["zero_limit"] and not fields["rw_x"]["zero_limit"]
    assert not fields["wheel_0_margin_nms"]["zero_limit"]
    if scenario == "laboratory":
        assert rotor["unit"] is None and margin["unit"] is None
        assert not margin["zero_limit"] and margin["label"] == "wheel_12_margin_nms"
    else:
        assert rotor["unit"] == margin["unit"] == "Н·м·с"
        assert "12" in rotor["label"] and "12" in margin["label"]
        assert margin["zero_limit"] and margin["groups"][0]["below_zero_samples"] == 1
        desc, traces = telemetry_series(item, "wheel_12_margin_nms")
        assert desc["zero_limit"] and traces[0]["points"] == [(0, 2), (1, -1)]


def test_components_and_tables_remain_separate_without_guessed_units():
    """Пропуск одной группы не смещает индекс другой; NaN/bool не становятся данными."""
    item = schedule([
        {"time_s": 20, "storage_used_bytes": [7, 40], "battery_reserve_margin_ah": -2, "custom_margin": 8},
        {"time_s": 10, "storage_used_bytes": [None, 30], "battery_reserve_margin_ah": 3},
        {"time_s": 30, "storage_used_bytes": [float("nan"), 80], "flag": True},
        {"time_s": float("inf"), "storage_used_bytes": [1000, 1000]},
        {"time_s": 20, "table": "external", "storage_used_bytes": [700, 800]},
    ])
    report = telemetry_summary(item)
    fields = {f["field"]: f for f in report["fields"]}
    assert report["rejected_rows"] == 1 and "flag" not in fields
    assert fields["custom_margin"]["unit"] is None and not fields["custom_margin"]["zero_limit"]
    assert fields["battery_reserve_margin_ah"]["groups"][0]["below_zero_samples"] == 1
    groups = fields["storage_used_bytes"]["groups"]
    first = next(g for g in groups if g["component"] == 0 and not g["table"])
    second = next(g for g in groups if g["component"] == 1 and not g["table"])
    assert first["samples"] == 1 and first["minimum"] == 7
    assert second["samples"] == 3 and second["minimum"] == 30 and second["maximum"] == 80
    desc, traces = telemetry_series(item, "storage_used_bytes")
    assert desc["unit"] == "байт" and len(traces) == 4
    assert next(t for t in traces if t["label"] == "Группа 2")["points"] == [(10, 30), (20, 40), (30, 80)]
    assert render_plot(item, "resources", field="storage_used_bytes").startswith(b"\x89PNG")


def test_antenna_default_and_state_times_use_antenna_contract():
    """Default — градусы; az/el относятся к концу скана, slew — к своему началу."""
    item = schedule([
        {"station_id": "A", "time_s": 10, "end_s": 20, "slew_start_s": 0,
         "elevation_margin_deg": 5, "az_deg": 120, "az_velocity_deg_s": .1, "slew_duration_s": 8},
        {"station_id": "B", "time_s": 10, "end_s": 20, "slew_start_s": 1,
         "elevation_margin_deg": 7, "az_deg": 150, "slew_duration_s": 4},
    ], "antennaarray")
    desc, groups = telemetry_series(item)
    assert desc["field"] == "elevation_margin_deg" and desc["unit"] == "°"
    assert {g["label"] for g in groups} == {"Станция A", "Станция B"}
    fields = {f["field"] for f in telemetry_summary(item)["fields"]}
    assert "battery_charge_ah" not in fields
    assert telemetry_series(item, "az_deg")[1][0]["points"] == [(20, 120)]
    rate_description, rate_traces = telemetry_series(item, "az_velocity_deg_s")
    assert rate_description["unit"] == "°/с" and rate_traces[0]["points"] == [(20, .1)]
    assert telemetry_series(item, "slew_duration_s")[1][1]["points"] == [(1, 4)]
    assert render_plot(item, "resources").startswith(b"\x89PNG")


def test_failed_twin_does_not_use_old_checked_schedule_trace():
    """Пустой новый L3 не показывается как старый успешный ресурсный профиль."""
    old = schedule([{"time_s": 0, "battery_charge_ah": 50}])
    violation = Violation(name="v", code="TELEMETRY_MISSING", message="Нет телеметрии", time_range=[0, 10])
    twin = NS(schedule=old, telemetry=[], success=False, feedback=NS(violations=[violation]))
    result = NS(schedule=old, twin=twin)
    report = telemetry_summary(result)
    assert report["fields"] == [] and report["twin_success"] is False
    assert report["violations"][0]["code"] == "TELEMETRY_MISSING"
    assert report["violations_total"] == 1
    with pytest.raises(PlannerError, match="PLOT_EMPTY"):
        render_plot(result, "resources")
    twin.telemetry = [{"time_s": 3, "battery_charge_ah": 1}]
    assert telemetry_series(result, "battery_charge_ah")[1][0]["points"] == [(3, 1)]
