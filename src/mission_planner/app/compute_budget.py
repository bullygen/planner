"""Операционные бюджеты job и наблюдение процессов через закреплённый psutil.

CPU/RSS измеряются на сетке supervisor, а не выдаются за kernel/cgroup hard
accounting. Строгие серверные RAM/CPU quota остаются в Podman/Quadlet.
"""

import json
import math
import os
import signal
import threading
import time

import psutil

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import atomic_json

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


def resolve_limits(request=None, *, data_root=None, kind="worker", snapshot=False):
    """GUI policy применяется к новым jobs; сохранённый бюджет не меняется при resume."""
    if kind not in ("worker", "trainer"):
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Неизвестная роль вычислительной службы")
    request = {} if request is None else request
    validate_limits(request)
    if snapshot:
        if set(request) != set(DEFAULT_LIMITS):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Сохранённый бюджет должен содержать все поля; восстановление из новых defaults запрещено")
        resolved = dict(request)
    else:
        if data_root is not None:
            from mission_planner.app.resource_policy import policy_status
            server = policy_status(data_root)["policies"][kind]
        else:
            server = default_limits()
        if any(value > server[key] for key, value in request.items()):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Запрошенный бюджет превышает серверный предел")
        resolved = server | request
    if data_root is not None:
        from mission_planner.app.resource_policy import resource_ceilings
        if any(resolved[key] > limit for key, limit in resource_ceilings()[kind].items()):
            raise PlannerError("RESOURCE_CAPACITY_EXCEEDED", "Бюджет задания превышает текущие серверные RAM/CPU", role=kind)
    return resolved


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


class ProcessMonitor:
    """Удерживать идентичности Process (PID + create_time), включая native setsid."""

    def __init__(self, process, marker, directory, limits):
        self.root = psutil.Process(process.pid) if process is not None else None
        self.marker, self.directory, self.limits = marker, directory, limits
        self.processes = {self.root} if self.root else set()
        self.started = time.monotonic()
        previous = directory / "usage.json"
        self.previous = json.loads(previous.read_text()) if previous.exists() else {}
        self.cpu_peak = 0.
        self.rss_peak = self.previous.get("peak_rss_bytes", 0)

    def discover(self, *, orphans=False):
        """После смерти parent найти только процессы с уникальным маркером этого claim."""
        try:
            if self.root is not None:
                self.processes.update(self.root.children(recursive=True))
        except psutil.NoSuchProcess:
            pass
        if orphans:
            for process in psutil.process_iter():
                try:
                    if process.environ().get("MISSION_PLANNER_JOB_MARKER") == self.marker:
                        self.processes.add(process)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        return self.processes

    def sample(self):
        """Сумма RSS может дважды учитывать shared pages; это явно консервативный предел."""
        cpu, rss = 0., 0
        for process in self.discover():
            try:
                if not process.is_running():
                    continue
                with process.oneshot():
                    times = process.cpu_times()
                    cpu += times.user + times.system + times.children_user + times.children_system
                    rss += process.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self.cpu_peak = max(self.cpu_peak, cpu)
        self.rss_peak = max(self.rss_peak, rss)
        return {"wall_time_s": self.previous.get("wall_time_s", 0.) + time.monotonic() - self.started,
                "cpu_time_s": self.previous.get("cpu_time_s", 0.) + self.cpu_peak,
                "rss_bytes": rss, "peak_rss_bytes": self.rss_peak,
                "accounting": "psutil_sampled_process_tree", "limits": self.limits}

    def exceeded(self, usage):
        return next((key for key in ("wall_time_s", "cpu_time_s", "rss_bytes")
                     if usage[key] >= self.limits[key]), None)

    def terminate(self, grace_s=2.):
        """SIGTERM → SIGKILL для этого job, без kill общего worker/container namespace."""
        for process in self.discover(orphans=True):
            try:
                process.send_signal(signal.SIGTERM)
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(list(self.processes), timeout=grace_s)
        # Нативный процесс мог успеть породить ещё одного ребёнка во время TERM.
        alive = set(alive) | {p for p in self.discover(orphans=True) if p.is_running()}
        for process in alive:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(list(alive), timeout=2.)
