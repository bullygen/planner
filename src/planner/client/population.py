"""Client-side L1. Each decision is an ordinary, reproducible MSB graph revision."""

import asyncio
import inspect
import math
import uuid
from copy import deepcopy

from planner.client.remote import RemoteError, _outside_job

_STOP = {'COMPLETE', 'FAILED', 'CANCELLED', 'DELETED', 'PAUSED', 'UNKNOWN_EXTERNAL_OUTCOME'}


def _invalid(message, **details):
    raise RemoteError('REMOTE_INPUT_INVALID', message, **details)


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _paths(paths, steps):
    if not isinstance(paths, dict) or not paths:
        _invalid('Задайте имена переменных и метрик')
    for key, path in paths.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(path, str):
            _invalid('Задайте имя и путь шага строками')
        step, _, field = path.partition('/')
        if step not in steps or not all(field.split('/')):
            _invalid('Нужны ID шага и путь к полю через /', path=path)


def _target(steps, path):
    step, *parts = path.split('/')
    values = steps[step]
    if parts[0] in ('operation', 'obj', 'attributes', 'task', 'after', 'compute_budget'):
        _invalid('Изменять можно только численные параметры операции', path=path)
    if parts[0] not in values:
        values = values.get('attributes', {})
    for i, key in enumerate(parts):
        if isinstance(values, list) and key.isdecimal() and str(int(key)) == key and int(key) < len(values):
            key = int(key)
        elif not isinstance(values, dict) or key not in values:
            _invalid('Параметр отсутствует в графе', path=path)
        if i == len(parts) - 1:
            if not _number(values[key]):
                _invalid('Нужен существующий численный параметр', path=path)
            return values, key
        values = values[key]


def validate_search(steps, *, variables, metrics, initial, generations=1, execution_kind='worker'):
    """The source editor and the client validate the same declaration without executing user code."""
    _paths(variables, steps)
    _paths(metrics, steps)
    if len(set(variables.values())) != len(variables):
        _invalid('Укажите отдельное поле для каждой переменной')
    if execution_kind not in ('worker', 'trainer') or type(generations) is not int or generations < 1:
        _invalid('Нужны очередь worker или trainer и положительное число поколений')
    if not isinstance(initial, list) or not initial:
        _invalid('Задайте непустую начальную популяцию')
    for path in variables.values():
        _target(steps, path)
    for point in initial:
        if (not isinstance(point, dict) or point.keys() != variables.keys()
                or not all(_number(value) for value in point.values())):
            _invalid('Для каждой переменной укажите конечное численное значение')


class Population:
    """One evolving branch per search. The source branch stays untouched."""

    def __init__(self, client, branch, revision, graph, *, compute_budget, environment, **search):
        self.client, self.graph = client, graph
        self.source_branch, self.source_revision = branch, revision
        self.branch = 'l1-' + uuid.uuid4().hex
        self.revision = revision
        self.search = deepcopy(search)
        self.options = dict(compute_budget=compute_budget, environment=environment,
                            execution_kind=search['execution_kind'])
        self.jobs = []
        self._source = None
        self._lock = asyncio.Lock()
        self._generation = 0

    def _submit(self, points):
        _outside_job()
        if self._source is None:
            self._source = self.client.workflow(self.source_branch, self.graph, revision=self.source_revision)
        graph = self._source['entity']
        validate_search(graph['steps'], **{**self.search, 'initial': points})
        if not self._generation:
            self.client.fork(self.revision, self.branch, request_key=self.branch)
        self._generation += 1
        pending = []
        for i, point in enumerate(points):
            candidate = deepcopy(graph)
            for name, value in point.items():
                target, key = _target(candidate['steps'], self.search['variables'][name])
                target[key] = value
            prefix = f'{self.branch}-{self._generation}-{i}'
            changed = self.client.configure(self.branch, self.revision, candidate,
                                            source_origin=self.graph, request_key=prefix + '-configure')
            self.revision = changed['revision']
            job = self.client.submit_pipeline(self.branch, self.revision, self.graph,
                                              bindings=self._source['bindings'], request_key=prefix, **self.options)
            self.jobs.append(job)
            pending.append((job, point, self._generation, i))
        return pending

    def _read(self, job, point, generation, index):
        status = job.status()['status']
        if status not in _STOP:
            return None
        metrics = {}
        if status == 'COMPLETE':
            for key, path in self.search['metrics'].items():
                step, _, field = path.partition('/')
                value = job.read_value('/' + field, step=step)['value']
                if not _number(value):
                    raise RemoteError('REMOTE_RESPONSE_INVALID', 'Нет численной метрики', job_id=job.job_id, path=path)
                metrics[key] = value
        return dict(job_id=job.job_id, revision=job.revision, generation=generation, index=index,
                    values=point, status=status, metrics=metrics)

    async def evaluate(self, points, *, poll_interval=.25):
        """Submit one generation and yield each completed measurement without waiting for earlier jobs."""
        if not _number(poll_interval) or poll_interval <= 0:
            _invalid('Укажите положительный интервал опроса')
        async with self._lock:
            pending = await asyncio.to_thread(self._submit, deepcopy(list(points)))
        while pending:
            for task in pending.copy():
                row = await asyncio.to_thread(self._read, *task)
                if row is not None:
                    pending.remove(task)
                    yield row
            if pending:
                await asyncio.sleep(poll_interval)

    async def run(self, next_population=None, *, poll_interval=.25):
        """Drive a synchronous or async optimizer receiving the measurements of the previous generation."""
        points = self.search['initial']
        limit = self.search['generations']
        if type(limit) is not int or limit < 1 or (limit > 1 and not callable(next_population)):
            _invalid('Для нескольких поколений укажите функцию выбора следующих значений')
        for generation in range(limit):
            rows = []
            async for row in self.evaluate(points, poll_interval=poll_interval):
                rows.append(deepcopy(row))
                yield row
            if generation + 1 < limit:
                if any(row['status'] != 'COMPLETE' for row in rows):
                    return
                points = next_population(rows)
                if inspect.isawaitable(points):
                    points = await points
                if not points:
                    return
