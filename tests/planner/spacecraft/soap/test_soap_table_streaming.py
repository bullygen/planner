"""SOAP spacecraft/svlbi: потоковые I/O контракты на 1–3 строках, без нагрузки."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from soap_adapter import outputs
from planner.plugins.twin.spacecraft.soap_twin import telemetry_rows
from tests.planner.spacecraft.soap.test_outputs_and_runner import EPHEMERIS_COLUMNS
from tests.planner.spacecraft.soap.test_outputs_and_runner import write_table


def test_missing_outputs_are_not_reported_as_corrupt(tmp_path):
    assert [issue.code for issue in outputs.inspect_artifacts(tmp_path, {}).issues] == ['1198_SIMULATOR_ARTIFACT_MISSING']


def test_numbered_soap_api_diagnostics(tmp_path):
    from soap_adapter import SoapAction
    from soap_adapter.payload import load_payload, validate_payload
    from soap_adapter.output_info import duration_roundoff_s
    with pytest.raises(ValueError, match='2258_SOAP_SCAN_VELOCITY'):
        SoapAction.scan(0, 1, [1, 2])
    with pytest.raises(ValueError, match='2267_SOAP_TIME_INVALID'):
        duration_roundoff_s('invalid', 1)
    sample = tmp_path / 'bad'
    sample.write_text('{')
    with pytest.raises(ValueError, match='2227_SOAP_CONFIG_JSON'):
        load_payload(sample)
    with pytest.raises(ValueError, match='1197_SIMULATOR_ARTIFACT_INVALID'):
        outputs.parse_table(sample)
    issues = validate_payload({'control_systems': {'control_order': {'first': 'g', 'second': 'bad'}}})
    assert '1411_control_order.second' in {i.code for i in issues}


def streaming_only(monkeypatch, paths):
    """Разрешено только последовательное чтение; учитываются чтения и закрытие."""
    paths = {p.resolve() for p in paths}
    original = Path.open
    opened = []

    class Stream:
        def __init__(self, stream):
            self.stream, self.lines = stream, 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def __iter__(self):
            return self

        def __next__(self):
            value = next(self.stream)
            self.lines += 1
            return value

        def read(self, *args):
            pytest.fail('SOAP table must not be read as a whole')

        readlines = seek = read

    def open_path(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        if path.resolve() in paths:
            stream = Stream(stream)
            opened.append(stream)
        return stream

    monkeypatch.setattr(Path, 'open', open_path)
    return opened


@pytest.mark.parametrize('vector,terminator', [(False, '#End of header'), (True, '#End of YAML header')])
def test_incremental_read_and_materialized_contract_are_identical(tmp_path, monkeypatch, terminator, vector):
    path = tmp_path/'telemetry.txt'
    columns = ('timestamp', 'value', 'center_of_pressure') if vector else ('timestamp', 'value')
    tail = ' 2 3 4' if vector else ''
    write_table(path, columns, ['2026-1-1T0:0:0.5 1'+tail, '', '2026-01-01T03:00:01.5+03:00 5'+tail], terminator)
    opened = streaming_only(monkeypatch, [path])
    iterator = outputs.iter_table_rows(path)
    assert not opened
    first = next(iterator)
    assert opened[0].lines == len(columns)+4  # заголовок и ровно одна строка данных
    assert not opened[0].stream.closed
    rows = [first, *iterator]
    assert opened[0].stream.closed
    names = ('timestamp', 'value', 'center_of_pressure_x', 'center_of_pressure_y', 'center_of_pressure_z') if vector else columns
    assert rows == [(names, datetime(2026, 1, 1, 0, 0, 0, 500000, tzinfo=timezone.utc), (1., 2., 3., 4.) if vector else (1.,)),
                    (names, datetime(2026, 1, 1, 0, 0, 1, 500000, tzinfo=timezone.utc), (5., 2., 3., 4.) if vector else (5.,))]
    table = outputs.parse_table(path)
    assert table.path == path.resolve() and table.columns == names
    assert table.timestamps == tuple(row[1] for row in rows)
    assert table.rows == tuple(row[2] for row in rows)
    assert table.column('value') == (1., 5.)
    assert len(opened) == 2 and all(stream.stream.closed for stream in opened)


@pytest.mark.parametrize('body,match', [
    ('', 'no data rows'),
    ('2026-1-1T0:0:0 1\n2026-1-1T0:0:1 2 3', 'row 2 has 3 columns'),
    ('2026-1-1T0:0:0 1\n2026-1-1T0:0:1 nan', 'non-finite'),
    ('2026-1-1T0:0:0 1\n2026-1-1T0:0:1 inf', 'non-finite'),
    ('2026-1-1T0:0:1 1\n2026-1-1T0:0:1 2', 'strictly increasing'),
    ('2026-1-1T0:0:1 1\n2026-1-1T0:0:0 2', 'strictly increasing'),
    ('2026-1-1T0:0:0 1\nnot-a-time 2', '2267_SOAP_TIME_INVALID'),
])
def test_invalid_late_rows_are_not_accepted_and_stream_is_closed(tmp_path, monkeypatch, body, match):
    path = tmp_path/'telemetry.txt'
    write_table(path, ('timestamp', 'value'), [body], '#End of header')
    opened = streaming_only(monkeypatch, [path])
    with pytest.raises(ValueError, match=match):
        outputs.parse_table(path)
    assert opened[0].stream.closed


@pytest.mark.parametrize('rows', [
    ['2026-1-1T0:0:0 1', '2026-1-1T0:0:1 1 2 3'],
    ['2026-1-1T0:0:0 1 2 3', '2026-1-1T0:0:1 1'],
])
def test_mixed_scalar_vector_width_never_changes_schema_mid_stream(tmp_path, rows):
    path = tmp_path/'telemetry.txt'
    write_table(path, ('timestamp', 'center_of_pressure'), rows, '#End of header')
    with pytest.raises(ValueError, match='row 2'):
        outputs.parse_table(path)


@pytest.mark.parametrize('content,match', [
    ('variables:\n- timestamp:\n', 'terminator is missing'),
    ('variables:\n- value:\n#End of header\n2026-1-1T0:0:0 1\n', 'leading timestamp'),
])
def test_header_validation_precedes_numeric_rows(tmp_path, content, match):
    path = tmp_path/'table.txt'; path.write_text(content)
    with pytest.raises(ValueError, match=match):
        outputs.parse_table(path)


@pytest.mark.parametrize('corrupt_middle', [False, True])
def test_artifact_inspection_checks_middle_rows_without_materializing_tables(tmp_path, monkeypatch, corrupt_middle):
    ephemeris, telemetry = tmp_path/'ephemeris.txt', tmp_path/'telemetry.txt'
    write_table(ephemeris, EPHEMERIS_COLUMNS,
        ['2026-1-1T0:0:0 1 2 3 4 5 6 1 0 0 0', '2026-1-1T0:0:1 2 3 4 5 6 7 1 0 0 0',
         '2026-1-1T0:0:2 3 4 5 6 7 8 1 0 0 0'], '#End of header')
    write_table(telemetry, ('timestamp', 'rw_1'),
        ['2026-1-1T0:0:0 1', '2026-1-1T0:0:1 '+('nan' if corrupt_middle else '2'),
         '2026-1-1T0:0:2 3'], '#End of YAML header')
    (tmp_path/'output_info.txt').write_text('START_TIME MODE FLAG DURATION ACTUAL_DURATION MOMENTUM FUEL\n')
    opened = streaming_only(monkeypatch, [ephemeris, telemetry])
    monkeypatch.setattr(outputs, 'parse_table', lambda *a: pytest.fail('Unnecessary full table materialization'))
    report = outputs.inspect_artifacts(tmp_path, {'simulation': {
        'start_time': '2026-01-01T00:00:00Z', 'interval': 2., 'step': 1., 'output_step': 1.}})
    assert report.complete is not corrupt_middle
    assert report.final_state == {'time': '2026-01-01T00:00:02Z', 'position_km': [3., 4., 5.],
                                 'velocity_km_s': [6., 7., 8.], 'quaternion_wxyz': [1., 0., 0., 0.]}
    assert all(stream.stream.closed for stream in opened)
    if corrupt_middle:
        assert any('non-finite' in issue.message for issue in report.issues)
    else:
        rows = telemetry_rows(SimpleNamespace(native_artifacts={'ephemeris': str(ephemeris), 'telemetry': str(telemetry)}),
                              '2026-01-01T00:00:00Z')
        assert len(rows) == 6
        assert rows[2]['time_s'] == 2. and rows[2]['coord_x'] == 3.
        assert rows[5] == {'table': 'telemetry', 'time_s': 2., 'rw_1': 3.}
