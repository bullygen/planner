"""ALMA: реальный сохранённый ответ и контролируемые HTTP/schema ошибки."""

from planner.domain.data import DataProduct

from pathlib import Path
from io import BytesIO
import urllib.error

import pytest

from planner.plugins.science.astrometry.flux.alma_flux import parse_flux_response
from planner.plugins.science.astrometry.flux.alma_flux import query_parameters
from planner.plugins.science.astrometry.flux.alma_flux import refresh_flux
from planner.errors import PlannerError

XML = Path(__file__).parent.joinpath("fixtures/alma/flux-2026.08.01.xml").read_bytes()
REQUEST = {"source_name": "J0854+2006", "date_utc": "2015-06-01", "frequency_hz": 233e9}


def test_live_saved_schema_keeps_four_digits_and_does_not_invent_stability():
    result = parse_flux_response(XML, query_parameters(**REQUEST))
    assert result["success"] and result["service_version"] == "2026.08.01"
    assert result["flux_jy"] == pytest.approx(1.8612303059877)
    assert result["nearest_measurement_offset_days"] == 1.
    assert result["data_conditions_raw"] == "9111" and result["data_conditions_schema"] == "uninterpreted"
    assert result["missing_quality_fields"] == ["compact_fraction", "fractional_variability"]
    assert "compact_fraction" not in result and "fractional_variability" not in result


def test_documented_three_digits_and_signed_nearest_measurement_age():
    raw = XML.replace(b"<TD>9111</TD>", b"<TD>911</TD>").replace(b"<TD>1.0</TD>", b"<TD>-1.0</TD>")
    result = parse_flux_response(raw, query_parameters(**REQUEST))
    assert result["data_conditions"]["time_bracketed"]
    assert result["nearest_measurement_offset_days"] == -1.


@pytest.mark.parametrize("before,after", [(b"J0854+2006", b"J0000+0000"), (b"2.33E11", b"1.0E11"),
    (b"01-Jun-2015", b"02-Jun-2015"), (b'unit="Jansky"', b'unit="mJy"'),
    (b"1.8612303059877", b"NaN"), (b"0.03219058133779422", b"-1.0")])
def test_mismatch_or_invalid_units_fail(before, after):
    with pytest.raises(PlannerError, match="ALMA_RESPONSE_INVALID"):
        parse_flux_response(XML.replace(before, after), query_parameters(**REQUEST))


def test_remote_failure_is_not_a_zero_flux_and_fallback_requires_opt_in():
    failed = parse_flux_response(XML.replace(b"<TD>0</TD>", b"<TD>2</TD>"), query_parameters(**REQUEST))
    assert not failed["success"] and "flux_jy" not in failed
    fallback = XML.replace(b"<TD>0</TD>", b"<TD>1</TD>")
    with pytest.raises(PlannerError, match="ALMA_RESPONSE_INVALID"):
        parse_flux_response(fallback, query_parameters(**REQUEST))
    assert parse_flux_response(fallback, query_parameters(**REQUEST, allow_fallback=True))["algorithm"] == "fallback"


def test_explicit_refresh_retries_mirror_and_roundtrips_original_bytes(monkeypatch):
    calls = []
    def fetch(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise urllib.error.URLError("test offline")
        return BytesIO(XML)
    monkeypatch.setattr("urllib.request.urlopen", fetch)
    snapshot = refresh_flux([REQUEST])
    assert len(calls) == 2 and "NAME=J0854%2B2006" in calls[0]
    assert snapshot.data["responses"][0]["votable_xml"].encode() == XML
    assert len(snapshot.data["responses"][0]["earlier_errors"]) == 1
    assert DataProduct.from_dict(snapshot.to_dict()).to_dict() == snapshot.to_dict()
    assert not snapshot.provenance["quality_complete"]


def test_flux_product_checks_original_response_and_keeps_its_own_copy():
    import hashlib
    from planner.plugins.science.data_products import FLUX, table_product

    checksum = hashlib.sha256(XML).hexdigest()
    estimate = {'response_sha256': checksum}
    tables = {'requests': [REQUEST], 'estimates': [estimate],
              'responses': [{'votable_xml': XML.decode(), 'sha256': checksum}]}
    snapshot = table_product(FLUX, name='flux', **tables)
    estimate['response_sha256'] = '0' * 64
    assert snapshot.data['estimates'][0]['response_sha256'] == checksum
    with pytest.raises(PlannerError, match='DATA_CONTENT_INVALID'):
        table_product(FLUX, name='changed', **tables)


def test_invalid_requests_never_make_network_calls(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("network should not run")
    monkeypatch.setattr("urllib.request.urlopen", unexpected)
    for request in ({**REQUEST, "date_utc": "20150601"}, {**REQUEST, "frequency_hz": float("nan")},
                    {**REQUEST, "source_name": ""}):
        with pytest.raises(PlannerError, match="ALMA_QUERY_INVALID"):
            refresh_flux([request])


def test_xml_entities_and_multiple_rows_are_rejected():
    for raw in (XML.replace(b"<!DOCTYPE", b"<!ENTITY x 'x'>\n<!DOCTYPE"),
                XML.replace(b"</TABLEDATA>", b"<TR><TD>0</TD></TR></TABLEDATA>")):
        with pytest.raises(PlannerError, match="ALMA_RESPONSE_INVALID"):
            parse_flux_response(raw, query_parameters(**REQUEST))


def test_msb_operation_preserves_catalogue_and_records_parent(monkeypatch):
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.plugins.science.data_products import CALIBRATION, table_product
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: BytesIO(XML))
    project = MissionProject(name="catalogue-test")
    catalogue = table_product(CALIBRATION, name="before")
    project.add_item(catalogue)
    before = catalogue.to_dict()
    planner = MissionPlanner(project)
    result = planner.run_task(catalogue, requests=[REQUEST], task='refresh_calibration_flux')
    assert result.provenance["parent_name"] == catalogue.name
    assert catalogue.to_dict() == before and result.name != catalogue.name
    assert project.get_item(result.name).data["responses"][0]["votable_xml"].encode() == XML
    assert planner.journal.entries
