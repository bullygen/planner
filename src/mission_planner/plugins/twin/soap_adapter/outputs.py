"""Parsing and completeness checks for SOAP text artifacts."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from mission_planner.ports.simulator import SimulationIssue

from mission_planner.plugins.twin.soap_adapter.issues import make_issue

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
        index = self.columns.index(name)
        if index == 0:
            raise ValueError("timestamp is not a numeric column")
        return tuple(row[index - 1] for row in self.rows)


@dataclass(frozen=True, slots=True)
class ArtifactReport:
    complete: bool
    final_state: Mapping[str, Any]
    artifacts: Mapping[str, str]
    issues: tuple[SimulationIssue, ...]
    action_outcomes: Mapping[str, Any] | None = None


def parse_timestamp(value: str) -> datetime:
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

    Колонки определяются заголовком и первой строкой (legacy вектор давления).
    Для подтверждения целого файла итератор нужно исчерпать: повреждение поздней
    строки не отменяет уже выданных отсчётов, но завершает чтение исключением.
    Память parser ограничена заголовком и текущей строкой.
    """
    source = Path(path).resolve()
    columns: list[str] = []
    in_variables = False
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
            raise ValueError(f"{source.name}: header terminator is missing")
        if not columns or columns[0] != "timestamp":
            raise ValueError(f"{source.name}: leading timestamp column is missing")

        names = tuple(columns)
        previous = None
        number = 0
        for raw in stream:
            parts = raw.split()
            if not parts:
                continue
            number += 1
            if number == 1 and columns[-1:] == ["center_of_pressure"] and len(parts) == len(columns) + 2:
                # SOAP v0.1: один элемент заголовка соответствует трём компонентам.
                names = (*columns[:-1], "center_of_pressure_x", "center_of_pressure_y", "center_of_pressure_z")
            if len(parts) != len(names):
                raise ValueError(f"{source.name}: row {number} has {len(parts)} columns, expected {len(names)}")
            timestamp = parse_timestamp(parts[0])
            values = tuple(float(value) for value in parts[1:])
            if not all(math.isfinite(value) for value in values):
                raise ValueError(f"{source.name}: row {number} contains non-finite data")
            if previous is not None and timestamp <= previous:
                raise ValueError(f"{source.name}: timestamps are not strictly increasing")
            previous = timestamp
            yield names, timestamp, values
        if not number:
            raise ValueError(f"{source.name}: no data rows")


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
        raise ValueError(f"ephemeris columns are missing: {missing}")
    row = ephemeris.rows[-1]
    values = {name: row[ephemeris.columns.index(name) - 1] for name in required}
    quaternion = [values[name] for name in ("quat_w", "quat_x", "quat_y", "quat_z")]
    norm = math.sqrt(sum(value * value for value in quaternion))
    if abs(norm - 1.0) > 1e-3:
        raise ValueError(f"final quaternion norm is {norm:g}, expected one")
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
    issues: list[SimulationIssue] = []
    final_state: dict[str, Any] = {}
    from mission_planner.plugins.twin.soap_adapter.output_info import parse_output_info
    action_outcomes = None
    try:
        action_outcomes = parse_output_info(paths['output_info'])
    except (OSError, UnicodeError, ValueError) as exc:
        issues.append(make_issue('SIMULATOR_ARTIFACT_INVALID', str(exc),
                                 'SOAP output-info не соответствует формату результатов действий.'))
    if validation_only:
        try:
            _table_endpoints(paths["ephemeris"])
        except (OSError, UnicodeError, ValueError) as exc:
            issues.append(
                make_issue(
                    "SIMULATOR_ARTIFACT_INVALID",
                    str(exc),
                    "Нативный parser-smoke не создал корректные проверочные файлы.",
                )
            )
        return ArtifactReport(not issues, final_state, artifacts, tuple(issues), action_outcomes)

    missing = [name for name, path in paths.items() if not path.is_file() or path.stat().st_size <= 0]
    if missing:
        issues.append(
            make_issue(
                "SIMULATOR_ARTIFACT_MISSING",
                f"SOAP artifacts are missing: {', '.join(missing)}",
                "SOAP не создал полный комплект ephemeris/telemetry/output-info.",
            )
        )
        # Доступный конечный отсчёт нужен и при отказе другого выхода.
    try:
        ephemeris = _table_endpoints(paths["ephemeris"])
        final_state = _final_state(ephemeris)
        telemetry = _table_endpoints(paths["telemetry"])
        simulation = payload.get("simulation", {})
        interval = float(simulation.get("interval", 0.0))
        output_step = float(simulation.get("output_step", simulation.get("step", 1.0)))
        tolerance = max(1e-6, min(output_step, float(simulation.get("step", output_step))) * 0.05)
        requested_start = parse_timestamp(str(simulation.get("start_time")))
        requested_end = requested_start + timedelta(seconds=interval)
        if ephemeris.timestamps[0] > requested_start + timedelta(seconds=tolerance):
            raise ValueError("ephemeris starts after the requested initial epoch")
        if ephemeris.timestamps[-1] < requested_end - timedelta(seconds=tolerance):
            raise ValueError(
                f"ephemeris ends at {ephemeris.timestamps[-1].isoformat()}, "
                f"before requested {requested_end.isoformat()}"
            )
        if telemetry.timestamps[-1] < requested_end - timedelta(seconds=tolerance):
            raise ValueError(
                f"telemetry ends at {telemetry.timestamps[-1].isoformat()}, "
                f"before requested {requested_end.isoformat()}"
            )
    except (OSError, TypeError, ValueError) as exc:
        issues.append(
            make_issue(
                "SIMULATOR_ARTIFACT_INVALID",
                str(exc),
                "Выходные файлы SOAP неполны или нарушают табличный контракт.",
            )
        )
    return ArtifactReport(not issues, final_state, artifacts, tuple(issues), action_outcomes)
