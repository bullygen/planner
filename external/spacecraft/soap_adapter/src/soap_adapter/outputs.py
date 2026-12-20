"""Parsing and completeness checks for SOAP text artifacts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from soap_adapter.contracts import SimulationIssue

from soap_adapter.errors import SoapAdapterError
from soap_adapter.issues import make_issue

_TIMESTAMP = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})T(\d{1,2}):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$"
)


@dataclass(frozen=True, slots=True)
class ParsedTable:
    path: Path
    columns: tuple[str, ...]
    timestamps: tuple[datetime, ...]
    rows: tuple[tuple[float, ...], ...]

    def column(self, name: str) -> tuple[float, ...]:
        if name not in self.columns[1:]:
            raise SoapAdapterError("2265_SOAP_TABLE_COLUMN", f"{self.path.name}: {name} is not a numeric column")
        index = self.columns.index(name)
        return tuple(row[index - 1] for row in self.rows)


@dataclass(frozen=True, slots=True)
class ArtifactReport:
    complete: bool
    final_state: Mapping[str, Any]
    artifacts: Mapping[str, str]
    issues: tuple[SimulationIssue, ...]
    action_outcomes: Mapping[str, Any] | None = None


def parse_timestamp(value: str) -> datetime:
    try:
        return _timestamp(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise SoapAdapterError("2267_SOAP_TIME_INVALID", f"Invalid SOAP timestamp {value!r}") from error


def _timestamp(value: str) -> datetime:
    match = _TIMESTAMP.match(value)
    if match:
        year, month, day, hour, minute, seconds = match.groups()
        whole, _, fraction = seconds.partition(".")
        microsecond = int((fraction + "000000")[:6])
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(whole),
            microsecond,
            timezone.utc,
        )
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iter_table_rows(path: str | Path) -> Iterator[tuple[tuple[str, ...], datetime, tuple[float, ...]]]:
    """SOAP spacecraft/svlbi: читать по строке, проверяя весь потреблённый prefix.

    Колонки определяются заголовком и первой строкой (вектор центра давления).
    Для подтверждения целого файла итератор нужно исчерпать: повреждение поздней
    строки не отменяет уже выданных отсчётов, но завершает чтение исключением.
    Память parser ограничена заголовком и текущей строкой.
    """
    source = Path(path).resolve()
    columns: list[str] = []
    in_variables = False
    if not source.is_file():
        raise SoapAdapterError("1198_SIMULATOR_ARTIFACT_MISSING", str(source))
    with source.open(encoding="utf-8", errors="replace") as stream:
        for raw in stream:
            stripped = raw.strip()
            if stripped in {"#End of header", "#End of YAML header"}:
                break
            if stripped == "variables:":
                in_variables = True
                continue
            if in_variables:
                match = re.match(r"^\s*-\s+([A-Za-z0-9_]+):\s*$", raw)
                if match:
                    columns.append(match.group(1))
        else:
            raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"{source.name}: header terminator is missing")
        if not columns or columns[0] != "timestamp":
            raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"{source.name}: leading timestamp column is missing")

        names = tuple(columns)
        previous = None
        number = 0
        for raw in stream:
            parts = raw.split()
            if not parts:
                continue
            number += 1
            if number == 1 and columns[-1:] == ["center_of_pressure"] and len(parts) == len(columns) + 2:
                # SOAP: один элемент заголовка соответствует трём компонентам.
                names = (*columns[:-1], "center_of_pressure_x", "center_of_pressure_y", "center_of_pressure_z")
            if len(parts) != len(names):
                raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"{source.name}: row {number} has {len(parts)} columns, expected {len(names)}")
            timestamp = parse_timestamp(parts[0])
            try:
                values = tuple(float(value) for value in parts[1:])
            except ValueError as exc:
                raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"{source.name}: row {number}: {exc}") from exc
            if not all(math.isfinite(value) for value in values):
                raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"{source.name}: row {number} contains non-finite data")
            if previous is not None and timestamp <= previous:
                raise SoapAdapterError("1225_SOAP_OUTPUT_INVALID", f"{source.name}: timestamps are not strictly increasing")
            previous = timestamp
            yield names, timestamp, values
        if not number:
            raise SoapAdapterError("1230_SOAP_TRACE_INCOMPLETE", f"{source.name}: no data rows")


def parse_table(path: str | Path) -> ParsedTable:
    """Материализовать таблицу для численного анализа; память результата O(N)."""
    source = Path(path).resolve()
    timestamps: list[datetime] = []
    rows: list[tuple[float, ...]] = []
    for columns, timestamp, values in iter_table_rows(source):
        timestamps.append(timestamp)
        rows.append(values)
    return ParsedTable(source, columns, tuple(timestamps), tuple(rows))


def _table_endpoints(path: Path) -> ParsedTable:
    """Проверить каждую строку, оставив только первый и последний отсчёты."""
    first = last = None
    for columns, timestamp, values in iter_table_rows(path):
        last = (timestamp, values)
        if first is None:
            first = last
    endpoints = (first,) if first is last else (first, last)
    return ParsedTable(path.resolve(), columns, tuple(row[0] for row in endpoints), tuple(row[1] for row in endpoints))


def _final_state(ephemeris: ParsedTable) -> dict[str, Any]:
    required = (
        "coord_x",
        "coord_y",
        "coord_z",
        "vel_x",
        "vel_y",
        "vel_z",
        "quat_w",
        "quat_x",
        "quat_y",
        "quat_z",
    )
    missing = [name for name in required if name not in ephemeris.columns]
    if missing:
        raise SoapAdapterError("2265_SOAP_TABLE_COLUMN", f"ephemeris columns are missing: {missing}")
    row = ephemeris.rows[-1]
    values = {name: row[ephemeris.columns.index(name) - 1] for name in required}
    quaternion = [values[name] for name in ("quat_w", "quat_x", "quat_y", "quat_z")]
    norm = math.sqrt(sum(value * value for value in quaternion))
    if abs(norm - 1.0) > 1e-3:
        raise SoapAdapterError("1197_SIMULATOR_ARTIFACT_INVALID", f"final quaternion norm is {norm:g}, expected one")
    return {
        "time": ephemeris.timestamps[-1].isoformat().replace("+00:00", "Z"),
        "position_km": [values[name] for name in ("coord_x", "coord_y", "coord_z")],
        "velocity_km_s": [values[name] for name in ("vel_x", "vel_y", "vel_z")],
        "quaternion_wxyz": quaternion,
    }


def inspect_artifacts(
    run_dir: str | Path,
    payload: Mapping[str, Any],
    *,
    validation_only: bool = False,
) -> ArtifactReport:
    """Parse artifacts and prove that they cover the requested interval."""

    root = Path(run_dir).resolve()
    paths = {
        "ephemeris": root / "ephemeris.txt",
        "telemetry": root / "telemetry.txt",
        "output_info": root / "output_info.txt",
    }
    artifacts = {
        name: path.as_posix()
        for name, path in paths.items()
        if path.is_file() and path.stat().st_size > 0
    }
    from soap_adapter.output_info import parse_output_info
    issues: list[SimulationIssue] = []
    final_state = {}
    action_outcomes = None
    required = ("ephemeris", "output_info") if validation_only else tuple(paths)
    missing = [key for key in required if key not in artifacts]
    if missing:
        issues.append(make_issue("1198_SIMULATOR_ARTIFACT_MISSING", f"SOAP artifacts are missing: {', '.join(missing)}",
                                 "SOAP не создал полный комплект выходных файлов."))
    for name in required:
        if name not in artifacts:
            continue
        try:
            if name == "output_info":
                action_outcomes = parse_output_info(paths[name])
                continue
            table = _table_endpoints(paths[name])
            if validation_only:
                continue
            if name == "ephemeris":
                final_state = _final_state(table)
            _check_interval(table, payload["simulation"])
        except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
            code = getattr(exc, "code", "1197_SIMULATOR_ARTIFACT_INVALID")
            issues.append(make_issue(code, f"{name}: {getattr(exc, 'message', str(exc))}",
                                     "Выходные файлы SOAP неполны или нарушают табличный контракт."))
    return ArtifactReport(not issues, final_state, artifacts, tuple(issues), action_outcomes)


def _check_interval(table, simulation):
    interval = float(simulation.get("interval", 0.0))
    output_step = float(simulation.get("output_step", simulation.get("step", 1.0)))
    tolerance = timedelta(seconds=max(1e-6, min(output_step, float(simulation.get("step", output_step))) * 0.05))
    requested_start = parse_timestamp(simulation.get("start_time"))
    requested_end = requested_start + timedelta(seconds=interval)
    if table.path.name == "ephemeris.txt" and table.timestamps[0] > requested_start + tolerance:
        raise SoapAdapterError("1230_SOAP_TRACE_INCOMPLETE", "ephemeris starts after the requested initial epoch")
    if table.timestamps[-1] < requested_end - tolerance:
        raise SoapAdapterError("1230_SOAP_TRACE_INCOMPLETE",
            f"{table.path.stem} ends at {table.timestamps[-1].isoformat()}, before requested {requested_end.isoformat()}")
