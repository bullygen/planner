"""Ошибки публичного API и стабильные номера в справочнике APS."""

import json
import re
from functools import cache
from importlib.resources import files


@cache
def _catalogue() -> dict[str, str]:
    entries = json.loads(files("planner").joinpath("error_codes.json").read_text(encoding="utf-8"))
    return {entry[5:]: entry for entry in entries}


def error_name(code: str) -> str:
    """Вернуть символьное имя из текущего или ранее сохранённого кода."""
    if isinstance(code, str) and re.fullmatch(r"[0-9]{4}_[A-Z][A-Z0-9_]*", code):
        return code[5:]
    return code


def error_code(code: str) -> str:
    """Привести прежнее имя к коду APS. Сохранить номер более нового сервера."""
    if not isinstance(code, str):
        return "0000_EXTERNAL_ERROR"
    name = error_name(code)
    return _catalogue().get(name, code if name != code else "0000_EXTERNAL_ERROR")


class PlannerError(ValueError):
    """Отказ с машинным кодом, объяснением и структурированными подробностями."""

    def __init__(self, code: str, message: str, **details):
        self.code = error_code(code)
        prefix = ""
        if self.code == "0000_EXTERNAL_ERROR" and error_name(code) != "EXTERNAL_ERROR":
            details.setdefault("source_code", code)
        if self.code == "0000_EXTERNAL_ERROR":
            source = details.get("source_code")
            if isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", source):
                # MSB can transport the exception text without its structured details.
                prefix = f"[{source}] "
        self.message, self.details = message, details
        super().__init__(f"{self.code}: {prefix}{message}")

    @property
    def symbol(self) -> str:
        """Имя семейства и причины для обработки внутри приложения."""
        return error_name(self.code)

    def to_dict(self) -> dict:
        """Вернуть безопасное представление без traceback и секретов."""
        return {"code": self.code, "message": self.message, "details": self.details}


class RemoteError(PlannerError):
    """Transport failure or refusal from the APS queue."""

    @staticmethod
    def require_client():
        """A worker must never wait for another job on the same queue."""
        import os
        if os.environ.get('MISSION_PLANNER_JOB_MARKER') or os.environ.get('APS_JOB_ID'):
            raise RemoteError('REMOTE_NESTED_JOB', 'Внутри задания используйте локальный MissionPlanner')
