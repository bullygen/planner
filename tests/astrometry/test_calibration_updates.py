"""Короткие offline проверки версий калибровок; без SOAP и загрузки каталогов."""

from mission_planner.domain.data import DataProduct

from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest

from mission_planner.scenarios.astrometry.alma_flux import refresh_flux
from mission_planner.domain import MissionProject, ScheduleCandidate
from mission_planner.scenarios.data_products import calibration_catalogue
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.calibration import CalibrationSourceSelector
from mission_planner.physics.astrometry.calibration import calibration_time
from mission_planner.physics.astrometry.calibration import measurement_evidence
from mission_planner.physics.astrometry.calibration import measurement_interval
from mission_planner.scenarios.astrometry.calibration_updates import apply_flux_snapshot
from mission_planner.physics.instrumentation.instrument_bands import default_receiver_bands

REQUEST = {"source_name": "J0854+2006", "date_utc": "2015-06-01", "frequency_hz": 233e9}
ASSIGNMENT = {"estimate_index": 0, "source_id": "local-oj287", "band": "GP4"}
XML = Path(__file__).parent.joinpath("fixtures/alma/flux-2026.08.01.xml").read_bytes()


@pytest.fixture
def inputs(monkeypatch):
    """Сохранённый ответ ALMA; качество здесь явно учебное, независимо от ответа."""
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: BytesIO(XML))
    snapshot = refresh_flux([REQUEST])
    measurement = {"epoch_utc": "2015-05-02T00:00:00Z", "evidence_ref": "synthetic-quality",
                   "flux_jy": .5, "compact_fraction": .9, "fractional_variability": .03}
    catalogue = calibration_catalogue(name="quality-before", sources=[{
        "source_id": "local-oj287", "ra_rad": 1., "dec_rad": .2, "frame": "ICRF",
        "roles": ["flux"], "priority": 1., "measurements": {"GP4": measurement}}])
    return catalogue, snapshot


def test_merge_preserves_dates_roundtrip_and_reparses_derived_flux(inputs):
    catalogue, snapshot = inputs
    before = catalogue.to_dict()
    snapshot.data["estimates"][0]["flux_jy"] = 999.  # Не доверяем редактируемой производной.
    result = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=default_receiver_bands())
    value = result.data["sources"][0]["measurements"]["GP4"]
    assert value["flux_jy"] == pytest.approx(1.8612303059877)
    assert value["compact_fraction"] == .9 and value["fractional_variability"] == .03
    assert value["flux_estimate"]["data_conditions_schema"] == "uninterpreted"
    evidence = value["quantity_evidence"]
    assert evidence["compact_fraction"]["epoch_utc"] == "2015-05-02T00:00:00Z"
    assert evidence["flux_jy"]["support_epochs_utc"] == ["2015-05-31T00:00:00.000000000Z"]
    begin, end = measurement_interval(value, 30.)
    assert begin == end == calibration_time("2015-06-01T00:00:00Z")
    assert catalogue.to_dict() == before
    assert DataProduct.from_dict(result.to_dict()).to_dict() == result.to_dict()
    assert result.provenance["flux_snapshot_name"] == snapshot.name


def test_selector_cannot_refresh_old_quality_with_new_flux(inputs):
    catalogue, snapshot = inputs
    result = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=default_receiver_bands())
    quality = CalibrationSourceSelector().select(result.data["sources"][0], result.data["sources"], bands=["GP4"],
        max_separation_deg=1., minimum_flux_jy={"GP4": 1.}, minimum_compactness=.8,
        max_fractional_variability=.1, epoch_utc="2015-06-01T00:00:01Z",
        max_measurement_age_days=30., visibility_check=lambda source: True)
    assert not quality["candidates"]
    assert quality["rejected"][0]["reasons"] == ["measurement_age:GP4"]


@pytest.mark.parametrize("changed", [
    {"estimate_index": -1}, {"estimate_index": True}, {"estimate_index": 1},
    {"source_id": "unknown"}, {"band": "GP3"},
])
def test_invalid_assignment_cannot_mutate_catalogue(inputs, changed):
    catalogue, snapshot = inputs
    original = catalogue.to_dict()
    with pytest.raises(PlannerError, match="CALIBRATION_UPDATE_INVALID"):
        apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT | changed], receiver_bands=default_receiver_bands())
    assert catalogue.to_dict() == original


def test_duplicate_band_and_changed_query_rejected(inputs):
    catalogue, snapshot = inputs
    with pytest.raises(PlannerError, match="CALIBRATION_UPDATE_INVALID"):
        apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT, ASSIGNMENT], receiver_bands=default_receiver_bands())
    snapshot.data["responses"][0]["query"]["FREQUENCY"] = "1e11"
    with pytest.raises(PlannerError, match="CALIBRATION_UPDATE_INVALID"):
        apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=default_receiver_bands())


def test_nearest_measurement_date_limits_future_fit_and_negative_age(inputs, monkeypatch):
    catalogue, _ = inputs
    # Обе характеристики свежие; устарела только опора модели потока.
    value = catalogue.data["sources"][0]["measurements"]["GP4"]
    value["epoch_utc"] = "2015-06-01T00:00:00Z"
    for offset in (40., -1.):
        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: BytesIO(
            XML.replace(b"<TD>1.0</TD>", f"<TD>{offset}</TD>".encode())))
        snapshot = refresh_flux([REQUEST])
        result = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=default_receiver_bands())
        begin, end = measurement_interval(result.data["sources"][0]["measurements"]["GP4"], 30.)
        assert not begin <= calibration_time("2015-06-01T00:00:00Z") <= end


def test_partial_component_evidence_is_not_silently_filled(inputs):
    value = deepcopy(inputs[0].data["sources"][0]["measurements"]["GP4"])
    value["quantity_evidence"] = {"flux_jy": {"epoch_utc": value["epoch_utc"], "evidence_ref": "only-flux"}}
    with pytest.raises(PlannerError, match="CALIBRATION_EVIDENCE_INVALID"):
        measurement_evidence(value)


@pytest.mark.parametrize("scenario_name", ["spacecraft", "svlbi"])
def test_msb_versions_catalogue_then_intent_and_drops_initial_schedule(inputs, scenario_name):
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.scenarios.spacecraft.spacecraft import demo_intent as spacecraft_intent
    from mission_planner.scenarios.svlbi import demo_intent as svlbi_intent

    catalogue, snapshot = inputs
    intent = (spacecraft_intent if scenario_name == "spacecraft" else svlbi_intent)()
    intent.initial_schedule = ScheduleCandidate(name="old-approximation", scenario=intent.scenario.clone(), goals=intent.goals.clone())
    original = intent.to_dict()
    project = MissionProject(name="offline-calibration")
    for entity in (catalogue, snapshot, intent):
        project.add_item(entity)
    planner = MissionPlanner(project)
    updated = planner.run_task(catalogue, snapshot_name=snapshot.name, assignments=[ASSIGNMENT], receiver_bands=intent.scenario.config['receiver_bands'], task='apply_calibration_flux')
    next_intent = planner.run_task(intent, catalogue_name=updated.name, task='apply_calibration_catalogue')
    key = "svlbi_calibration" if scenario_name == "svlbi" else "calibration"
    assert next_intent.scenario.config[key]["catalogue"] == updated.to_dict()
    assert next_intent.initial_schedule is None and intent.to_dict() == original
    assert next_intent.name != intent.name and planner.journal.entries
    assert next_intent.provenance["requires_scheduling"]


@pytest.mark.parametrize("scenario_name", ["spacecraft", "svlbi"])
def test_both_window_builders_honor_independent_stale_compactness(scenario_name):
    from mission_planner.scenarios.svlbi import catalogue_demo_intent
    from mission_planner.scenarios.svlbi_calibration import calibration_options as vlbi_options
    from spacecraft.test_calibration_planning import program
    from mission_planner.scenarios.spacecraft.spacecraft_calibration import calibration_options as sd_options

    intent = program() if scenario_name == "spacecraft" else catalogue_demo_intent()
    key = "calibration" if scenario_name == "spacecraft" else "svlbi_calibration"
    for source in intent.scenario.config[key]["catalogue"]["data"]["sources"]:
        for measurement in source["measurements"].values():
            entries = measurement_evidence(measurement)
            entries["compact_fraction"]["epoch_utc"] = "2000-01-01T00:00:00Z"
            measurement["quantity_evidence"] = entries
    if scenario_name == "spacecraft":
        options, rejected = sd_options(intent.scenario, intent.goals.get_items()[0])
    else:
        goal = next(g for g in intent.goals.get_items() if g.kind == "calibration_scan")
        options, rejected = vlbi_options(intent.scenario, intent.goals, goal)
    assert not options and rejected
