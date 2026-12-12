"""Server admission and process supervision; shared budget types remain in planner."""

import json
import signal
import time

import psutil

from aps_app.jobs.queue import resource_policy
from planner.errors import PlannerError
from planner.runtime.compute_budget import DEFAULT_LIMITS, RuntimeBudget, default_limits, validate_limits

__all__ = ['DEFAULT_LIMITS', 'ProcessMonitor', 'RuntimeBudget', 'default_limits', 'resolve_limits', 'validate_limits']


def resolve_limits(request=None, *, data_root=None, kind="worker", snapshot=False):
    """GUI policy применяется к новым jobs; сохранённый бюджет не меняется при resume."""
    if kind not in ("worker", "trainer"):
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Неизвестная роль вычислительной службы")
    request = {} if request is None else request
    validate_limits(request)
    ceilings = {}
    if snapshot:
        if set(request) != set(DEFAULT_LIMITS):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Сохранённый бюджет должен содержать все поля; восстановление из новых defaults запрещено")
        resolved = dict(request)
        if data_root is not None:
            ceilings = resource_policy.resource_ceilings()[kind]
    else:
        if data_root is not None:
            status = resource_policy.policy_status(data_root)
            server = status["policies"][kind]
            ceilings = status["ceilings"][kind]
        else:
            server = default_limits()
        if any(value > server[key] for key, value in request.items()):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Запрошенный бюджет превышает серверный предел")
        resolved = server | request
    if any(resolved[key] > limit for key, limit in ceilings.items()):
        raise PlannerError("RESOURCE_CAPACITY_EXCEEDED", "Бюджет задания превышает текущие серверные RAM/CPU", role=kind)
    return resolved


class ProcessMonitor:
    """Удерживать идентичности Process (PID + create_time), включая native setsid."""

    def __init__(self, process, marker, directory, limits):
        try:
            self.root = psutil.Process(process.pid) if process is not None else None
        except psutil.NoSuchProcess:
            self.root = None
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
                'preparation_wall_time_s': self.previous.get('preparation_wall_time_s', 0.),
                "cpu_time_s": self.previous.get("cpu_time_s", 0.) + self.cpu_peak,
                "rss_bytes": rss, "peak_rss_bytes": self.rss_peak,
                "accounting": "psutil_sampled_process_tree", "limits": self.limits}

    def exceeded(self, usage):
        return next((key for key in ("wall_time_s", "cpu_time_s", "rss_bytes")
                     if usage[key] >= self.limits[key]), None)

    def terminate(self, grace_s=2.):
        """Сначала SIGTERM, затем SIGKILL для этого job, без kill общего worker/container namespace."""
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
        _, survivors = psutil.wait_procs(list(alive), timeout=2.)
        for process in survivors:
            try:
                if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                    raise PlannerError('JOB_EXECUTOR_NOT_STOPPED', 'Не подтверждено завершение дерева процессов задания')
            except psutil.NoSuchProcess:
                pass
