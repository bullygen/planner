"""SOAP stdout/stderr normalization and the executable status catalogue."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from soap_adapter.contracts import SimulationIssue, SimulationStatus

STATUS_DOCUMENT = Path(__file__).resolve().parent / "STATUS_CODES.md"
WHEEL_NO_PLAN_MARKER = "NO PLAN FOR COMBINING 3 REACTION WHEELS"

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_BROKEN_ANSI = re.compile(r"\x1b\[[0-9;]*")
_CODE = re.compile(r"#(?P<code>[A-Za-z0-9]+(?:_[A-Za-z0-9_.\[\]-]+)?)")
_TABLE_ROW = re.compile(
    r"^\|\s*(?P<code>[^|]+?)\s*\|\s*`(?P<message>[^`]*)`\s*\|\s*(?P<description>.*?)\s*\|$"
)


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    code: str
    message_template: str
    description: str
    severity: str


def strip_ansi(text: str) -> str:
    """Remove both valid and known malformed SOAP ANSI prefixes."""

    return _BROKEN_ANSI.sub("", _ANSI.sub("", text)).replace("\r", "")


def _severity(code: str, description: str, message: str) -> str:
    lower = description.lower()
    if code == "9" or "предупреждение" in lower:
        return "warning"
    if any(
        marker in message
        for marker in (
            "No polygons given, skipping",
            "Unable to open koeffs vtk file",
            "Incorrect magnetic field data filename",
        )
    ):
        return "warning"
    return "error"


@lru_cache(maxsize=1)
def load_catalog() -> tuple[CatalogEntry, ...]:
    """Load every documented SOAP status row as runtime classifier data."""

    entries: list[CatalogEntry] = []
    try:
        lines = STATUS_DOCUMENT.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise RuntimeError(f"2224_SOAP_CATALOGUE_INVALID: {error}") from error
    for raw in lines:
        match = _TABLE_ROW.match(raw)
        if not match:
            continue
        code = match.group("code").strip()
        message = match.group("message").strip()
        description = match.group("description").strip()
        if code == "Номер ошибки":
            continue
        entries.append(
            CatalogEntry(
                code=code,
                message_template=message,
                description=description,
                severity=_severity(code, description, message),
            )
        )
    if not entries:
        raise RuntimeError(f"2224_SOAP_CATALOGUE_INVALID: SOAP status catalogue is empty: {STATUS_DOCUMENT}")
    return tuple(entries)


def _template_pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"(<[^>]+>)", template)
    pattern = "".join(".+?" if part.startswith("<") else re.escape(part) for part in parts)
    return re.compile(pattern, re.IGNORECASE)


def _catalog_entry(code: str, message: str) -> CatalogEntry | None:
    def matches(template: str) -> bool:
        pattern = re.escape(template)
        pattern = pattern.replace(r"\[i\]", r"\[[^\]]+\]")
        pattern = pattern.replace(r"\[block\]", r"\[[^\]]+\]")
        return re.fullmatch(pattern, code) is not None

    candidates = [entry for entry in load_catalog() if matches(entry.code)]
    for entry in candidates:
        if _template_pattern(entry.message_template).search(message):
            return entry
    return candidates[0] if candidates else None


def _unnumbered_entries() -> Iterable[CatalogEntry]:
    return (
        entry
        for entry in load_catalog()
        if entry.code in {"—", "-"} and entry.message_template != "вывод отсутствует"
    )


def make_issue(
    code: str,
    message: str,
    description: str,
    *,
    severity: str = "error",
) -> SimulationIssue:
    return SimulationIssue(severity, code, strip_ansi(message).strip(), description)


def parse_soap_issues(
    stdout: str,
    stderr: str,
    *,
    exit_code: int | None = None,
    timed_out: bool = False,
    cancelled: bool = False,
) -> tuple[SimulationIssue, ...]:
    """Parse all known and unknown SOAP diagnostics without trusting exit code."""

    issues: list[SimulationIssue] = []
    seen: set[tuple[str, str]] = set()

    for stream_name, text in (("stdout", stdout), ("stderr", stderr)):
        for raw in strip_ansi(text).splitlines():
            line = raw.strip()
            if not line:
                continue
            match = _CODE.search(line)
            if match:
                code = match.group("code")
                entry = _catalog_entry(code, line)
                issue = make_issue(
                    code,
                    line,
                    entry.description if entry else "Неизвестный код SOAP; сохранён фактический вывод.",
                    severity=entry.severity if entry else "error",
                )
            else:
                entry = next(
                    (
                        item
                        for item in _unnumbered_entries()
                        if _template_pattern(item.message_template).search(line)
                    ),
                    None,
                )
                if entry is not None:
                    issue = make_issue(
                        "1233_SOAP_WARNING" if entry.severity == "warning" else "1219_SOAP_ERROR",
                        line,
                        entry.description,
                        severity=entry.severity,
                    )
                elif stream_name == "stderr":
                    issue = make_issue(
                        "1612_UNKNOWN_NATIVE_ERROR",
                        line,
                        "SOAP записал неизвестное сообщение в stderr.",
                    )
                else:
                    continue
            key = (issue.code, issue.message)
            if key not in seen:
                seen.add(key)
                issues.append(issue)

    if timed_out:
        issues.append(make_issue("1503_TIMEOUT", "SOAP execution timed out", "Превышен лимит времени выполнения."))
    if cancelled:
        issues.append(make_issue("0196_CANCELLED", "SOAP execution was cancelled", "Выполнение отменено вызывающей стороной."))
    if exit_code not in (None, 0) and not any(issue.severity == "error" for issue in issues):
        issues.append(
            make_issue(
                "0935_PROCESS_EXIT",
                f"SOAP exited with code {exit_code}",
                "SOAP завершился с ненулевым кодом без распознанного сообщения.",
            )
        )
    return tuple(issues)


def status_from_issues(issues: Iterable[SimulationIssue]) -> SimulationStatus | None:
    errors = tuple(issue for issue in issues if issue.severity == "error")
    if not errors:
        return None
    # SOAP emits its own numbers; the adapter also accepts saved and numbered symbolic issues.
    codes = {re.sub(r"^[0-9]{4}_(?=[A-Z])", "", issue.code) for issue in errors}
    if codes & {"21", "THRUSTER_ALLOCATION", "ORBIT_IMPULSE_UNSUPPORTED", "SOAP_ACTION_NOT_OBSERVED"} or any(
        WHEEL_NO_PLAN_MARKER in issue.message for issue in errors
    ):
        return SimulationStatus.INFEASIBLE
    input_prefixes = ("01", "02", "03", "04", "05", "06", "07", "08", "09", "11", "12", "13", "14", "15", "16", "17", "LOCAL_")
    if all(code.startswith(input_prefixes) or code == "SRP_UNAVAILABLE" for code in codes):
        return SimulationStatus.INPUT_INVALID
    if "TIMEOUT" in codes:
        return SimulationStatus.TIMEOUT
    if "CANCELLED" in codes:
        return SimulationStatus.CANCELLED
    return SimulationStatus.FAILED
