"""Durable container bindings and replay protection, not a second job queue."""

import fcntl
import json
import os
import sqlite3
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from aps_app.launcher.protocol import attempt_identity, canonical
from planner.errors import PlannerError


class LaunchStore:
    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = self.directory.lstat()
        if (not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid()
                or stat.S_IMODE(mode.st_mode) & 0o077):
            raise PlannerError('LAUNCH_STATE_UNSAFE', 'Launcher state требует личный каталог 0700')
        self.path = self.directory / 'launcher.sqlite'
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            mode = os.fstat(descriptor)
            if not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) & 0o077:
                raise PlannerError('LAUNCH_STATE_UNSAFE', 'Launcher ledger требует личный обычный файл')
        finally:
            os.close(descriptor)
        with self.connect() as connection:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    job TEXT NOT NULL, generation INTEGER NOT NULL, identity TEXT NOT NULL,
                    record TEXT NOT NULL, PRIMARY KEY (job, generation));
            ''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute('PRAGMA synchronous=FULL')
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @contextmanager
    def lock(self, job):
        # job has already passed protocol validation. Never use caller paths.
        descriptor = os.open(self.directory / (job + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise PlannerError('LAUNCH_BUSY', 'Другая команда управляет этой попыткой; повторите с новым nonce') from error
            yield
        finally:
            os.close(descriptor)

    def admit(self, payload, plan):
        """Called under the per-job lock. Consume nonce and bind identity atomically."""
        job, generation = payload['job_id'], payload['generation']
        identity = attempt_identity(payload)
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                connection.execute('INSERT INTO nonces VALUES (?, ?)', (payload['nonce'], payload['expires_at']))
            except sqlite3.IntegrityError as error:
                raise PlannerError('LAUNCH_REPLAY', 'Nonce уже использован') from error
            latest = connection.execute('SELECT generation, identity, record FROM attempts WHERE job=? ORDER BY generation DESC LIMIT 1', (job,)).fetchone()
            if latest and generation < latest[0]:
                raise PlannerError('LAUNCH_STALE', 'Устаревшая generation')
            if latest and generation == latest[0]:
                if identity != latest[1]:
                    raise PlannerError('LAUNCH_CONFLICT', 'Та же попытка имеет другие закреплённые входы')
                record = json.loads(latest[2])
                if plan is not None and record['phase'] != 'STOPPED' and plan != record['plan']:
                    raise PlannerError('LAUNCH_POLICY_CHANGED', 'Политика прежней попытки изменилась; разрешены inspect/stop')
                return record
            if payload['action'] not in {'start', 'stop'}:
                raise PlannerError('LAUNCH_NOT_FOUND', 'Launcher не принимал эту попытку')
            if latest and json.loads(latest[2])['phase'] != 'STOPPED':
                raise PlannerError('LAUNCH_PREVIOUS_ACTIVE', 'Сначала подтвердите остановку прежней попытки')
            record = {'job_id': job, 'generation': generation, 'identity': identity, 'plan': plan,
                'phase': 'ADMITTED', 'container_id': None, 'kernel': None, 'gate_opened': False,
                'stop_proof': None, 'created_at': time.time(), 'updated_at': time.time()}
            if payload['action'] == 'stop':
                # A stop racing the first start must fence that delayed start.
                # The per-job lock and this durable row precede any create intent.
                record.update(phase='STOPPED', stop_proof={'method': 'no-create-intent'})
            connection.execute('INSERT INTO attempts VALUES (?, ?, ?, ?)', (job, generation, identity, canonical(record).decode()))
            return record

    def save(self, record, **changes):
        record = record | changes | {'updated_at': time.time()}
        with self.connect() as connection:
            result = connection.execute('UPDATE attempts SET record=? WHERE job=? AND generation=? AND identity=?',
                (canonical(record).decode(), record['job_id'], record['generation'], record['identity']))
            if result.rowcount != 1:
                raise PlannerError('LAUNCH_STATE_LOST', 'Не найдена привязка попытки')
        return record
