"""Keep a claimed attempt alive during filesystem work without changing job state."""

import json
import threading
import time

from aps_app.jobs.execution.invocation import JobInterrupted
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json


class ClaimKeeper:
    def __init__(self, jobs, job, directory):
        self.jobs, self.job, self.directory = jobs, job, directory
        self.started = time.monotonic()
        path = directory / 'usage.json'
        self.previous = json.loads(path.read_text()) if path.exists() else {}
        self.wall_limit = job['attributes']['compute_budget']['wall_time_s']
        self.preparing = True
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.state, self.error, self.last_success = job, None, self.started
        self.thread = None

    def _beat(self):
        state = self.jobs.queue.heartbeat(self.job['id'], self.job['token'], self.job['fencing_token'])
        with self.lock:
            self.state, self.last_success = state, time.monotonic()

    def _run(self):
        while not self.stop.wait(min(10., self.jobs.queue.lease_seconds / 3.)):
            try:
                self._beat()
            except Exception as error:  # noqa: BLE001 - surface SQL/ownership failures in the supervisor thread
                with self.lock:
                    self.error = error
                return

    def __enter__(self):
        if self.previous.get('wall_time_s', 0.) is None or self.previous.get('cpu_accounting_complete') is False:
            raise PlannerError('JOB_USAGE_UNCONFIRMED', 'Прежняя попытка не сохранила полный расход бюджета; автоматический resume запрещён')
        self._beat()
        self.thread = threading.Thread(target=self._run, name='aps-claim-' + self.job['id'], daemon=True)
        self.thread.start()
        return self

    def check(self, *, controls=True, budget=True):
        with self.lock:
            state, error, last = self.state, self.error, self.last_success
        if error is not None:
            raise error
        if time.monotonic() - last >= self.jobs.queue.lease_seconds:
            raise PlannerError('JOB_LEASE_EXPIRED', 'Не подтверждено своевременное продление lease')
        if budget and self.previous.get('wall_time_s', 0.) + time.monotonic() - self.started >= self.wall_limit:
            raise PlannerError('COMPUTE_BUDGET_EXHAUSTED', 'Исчерпан wall-time бюджет вместе с подготовкой входов')
        if controls and state['status'] == 'RUNNING' and state['requested'] in {'pause', 'cancel'}:
            raise JobInterrupted('PAUSED' if state['requested'] == 'pause' else 'CANCELLED')

    def finish_preparation(self, *, guarded=False):
        """Persist elapsed staging time once, before the process monitor starts."""
        if not self.preparing:
            return
        elapsed = time.monotonic() - self.started
        value = self.previous | {'wall_time_s': self.previous.get('wall_time_s', 0.) + elapsed,
            'preparation_wall_time_s': self.previous.get('preparation_wall_time_s', 0.) + elapsed,
            'preparation_accounting': 'supervisor_wall_clock; CPU/RSS measured separately for executor'}
        if guarded:
            atomic_json(self.directory / 'usage.json', value)
        else:
            with self.jobs.publication_guard(self.job['id'], self.job['token'], generation=self.job['fencing_token'],
                                            allow_expired=True, allow_terminal=True):
                atomic_json(self.directory / 'usage.json', value)
        self.preparing = False

    def __exit__(self, error_type, error, traceback):
        self.stop.set()
        self.thread.join(timeout=5.)
        if self.thread.is_alive():
            raise PlannerError('JOB_HEARTBEAT_UNAVAILABLE', 'Не завершён SQL heartbeat; требуется проверка coordinator')
        self.finish_preparation()
        return False
