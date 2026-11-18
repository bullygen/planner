"""Операционные бюджеты job и наблюдение процессов через закреплённый psutil.

CPU/RSS измеряются на сетке supervisor, а не выдаются за kernel/cgroup hard
accounting. Строгие серверные RAM/CPU quota остаются в Podman/Quadlet.
"""

import json
import math
import os
import threading
import time

from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json

DEFAULT_LIMITS = {"wall_time_s": 86400., "cpu_time_s": 345600., "rss_bytes": 8 * 1024**3,
                  "cpu_count": 1, "simulator_calls": 10000, "cancel_grace_s": 30.}


def default_limits():
    """Начальные настройки до изменения администратором через GUI."""
    server = dict(DEFAULT_LIMITS)
    try:
        configured = json.loads(os.environ.get("MISSION_PLANNER_JOB_LIMITS", "{}"))
    except ValueError:
        raise PlannerError("COMPUTE_BUDGET_INVALID", "MISSION_PLANNER_JOB_LIMITS должен содержать JSON object бюджета") from None
    validate_limits(configured)
    server.update(configured)
    return server


def validate_limits(config):
    """Проверка единиц/типов без ограничения значений прежними defaults."""
    if not isinstance(config, dict) or set(config) - DEFAULT_LIMITS.keys():
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Неизвестное поле вычислительного бюджета")
    try:
        invalid = any(type(value) not in (int, float) or not math.isfinite(value)
                      or (value < 0 if key == 'simulator_calls' else value <= 0) for key, value in config.items())
    except OverflowError:
        invalid = True
    if invalid:
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Нужны положительные конечные пределы; simulator_calls допускает ноль")
    if any(key in config and int(config[key]) != config[key] for key in ("rss_bytes", "simulator_calls", "cpu_count")):
        raise PlannerError("COMPUTE_BUDGET_INVALID", "RAM, CPU и число запусков задаются целыми числами")


def resolve_limits(request=None, *, snapshot=False):
    """Validate a local budget without reading accounts or server resource policy."""
    request = {} if request is None else request
    validate_limits(request)
    if snapshot:
        if set(request) != set(DEFAULT_LIMITS):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Сохранённый бюджет должен содержать все поля")
        return dict(request)
    limits = default_limits()
    if any(value > limits[key] for key, value in request.items()):
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Запрошенный бюджет превышает локальный предел")
    return limits | request


class RuntimeBudget:
    """Атомарный счётчик вызовов симулятора и elapsed wall time в worker child."""

    def __init__(self, directory, limits):
        self.directory, self.limits = directory, limits
        self.started = time.monotonic()
        usage = directory / "usage.json"
        self.previous_wall = json.loads(usage.read_text()).get("wall_time_s", 0.) if usage.exists() else 0.
        path = directory / "simulator-calls.json"
        self.calls = json.loads(path.read_text())["count"] if path.exists() else 0
        atomic_json(path, {"count": self.calls, "limit": limits["simulator_calls"], "includes_validation": True})
        self.lock = threading.Lock()

    def check(self):
        if self.previous_wall + time.monotonic() - self.started >= self.limits["wall_time_s"]:
            raise PlannerError("COMPUTE_BUDGET_EXHAUSTED", "Исчерпан wall-time бюджет задания")

    def consume_simulator_call(self):
        with self.lock:
            self.check()
            if self.calls >= self.limits["simulator_calls"]:
                raise PlannerError("COMPUTE_BUDGET_EXHAUSTED", "Исчерпан бюджет вызовов симулятора")
            self.calls += 1
            atomic_json(self.directory / "simulator-calls.json", {"count": self.calls,
                        "limit": self.limits["simulator_calls"], "includes_validation": True})

