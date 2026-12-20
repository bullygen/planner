"""Explicit HTTP execution against an APS project, using its existing MSB queue."""

import base64
import hashlib
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from planner.errors import RemoteError, error_code


def _identifier(value, *, response=False):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', value):
        if response:
            raise RemoteError('REMOTE_RESPONSE_INVALID', 'Сервер не указал корректный идентификатор')
        raise RemoteError('REMOTE_INPUT_INVALID', 'Нужен идентификатор проекта, ветви или задания')
    return value


def _request_key(key):
    return uuid.uuid4().hex if key is None else key


@dataclass(frozen=True)
class JobResultRef:
    """An authorized server address for a result and its manifest, not a CAS byte reference."""
    project_id: str
    job_id: str
    revision: str
    entity_name: str | None
    manifest_name: str


@dataclass(frozen=True)
class LogChunk:
    data: bytes
    offset: int
    next_offset: int
    size_bytes: int
    available: bool
    at_end: bool
    terminal: bool

    @property
    def text(self):
        """Convenient display; use data with a streaming decoder across UTF-8 chunk boundaries."""
        return self.data.decode('utf-8', errors='replace')


@dataclass(frozen=True)
class JobHandle:
    client: 'RemotePlanner' = field(repr=False, compare=False)
    job_id: str
    revision: str
    request_key: str | None = None

    def _state(self, timeout=None):
        value = self.client._request('GET', '/jobs/' + _identifier(self.job_id), timeout=timeout)
        if value.get('id') != self.job_id or value.get('revision') != self.revision:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Ответ не принадлежит закреплённому заданию и ревизии')
        return value

    def status(self):
        return self._state()

    def wait(self, timeout=60., *, poll_interval=.25):
        """Wait for completion or a state requiring intervention; timeout does not cancel."""
        RemoteError.require_client()
        if (type(timeout) not in (float, int) or not math.isfinite(timeout) or timeout <= 0
                or type(poll_interval) not in (float, int) or not math.isfinite(poll_interval) or poll_interval <= 0):
            raise RemoteError('REMOTE_INPUT_INVALID', 'Нужны конечные положительные timeout и poll_interval')
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{error_code('REMOTE_JOB_WAIT_TIMEOUT')}: Ожидание задания истекло, само задание не отменено")
            try:
                state = self._state(timeout=remaining)
            except RemoteError as error:
                if error.code == '1008_REMOTE_UNAVAILABLE' and time.monotonic() >= deadline:
                    raise TimeoutError(f"{error_code('REMOTE_JOB_POLL_TIMEOUT')}: Ожидание ответа истекло, состояние задания неизвестно") from error
                raise
            if state['status'] in {'COMPLETE', 'FAILED', 'CANCELLED', 'PAUSED', 'UNKNOWN_EXTERNAL_OUTCOME'}:
                return state
            time.sleep(min(poll_interval, max(0., deadline - time.monotonic())))

    def control(self, action, *, expected_version=None, request_key=None):
        if action == 'resume':
            RemoteError.require_client()
        version = self.status()['version'] if expected_version is None else expected_version
        try:
            return self.client._request('POST', '/jobs/' + _identifier(self.job_id) + '/control',
                body={'action': action, 'expected_version': version},
                request_key=_request_key(request_key))
        except RemoteError as error:
            if error.code in {'1008_REMOTE_UNAVAILABLE', '1006_REMOTE_RESPONSE_INVALID'}:
                error.details.update(job_id=self.job_id, action=action, expected_version=version)
            raise

    def command_receipt(self, request_key):
        return self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/commands',
                                     params={'request_key': request_key})

    def cancel(self, **options):
        return self.control('cancel', **options)

    def pause(self, **options):
        return self.control('pause', **options)

    def resume(self, **options):
        return self.control('resume', **options)

    def logs(self, *, offset=0, limit=65536):
        value = self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/logs',
                                     params={'offset': offset, 'limit': limit})
        try:
            return LogChunk(data=base64.b64decode(value['data_base64'], validate=True),
                            **{name: value[name] for name in ('offset', 'next_offset', 'size_bytes', 'available', 'at_end', 'terminal')})
        except (KeyError, ValueError, TypeError) as error:
            raise RemoteError('REMOTE_RESPONSE_INVALID', 'Некорректная страница журнала') from error

    @property
    def result_ref(self):
        value = self.status().get('result_ref')
        if value is None:
            return None
        if (not isinstance(value, dict) or value.get('project_id') != self.client.project_id
                or value.get('job_id') != self.job_id or value.get('revision') != self.revision
                or value.get('manifest_name') != self.job_id):
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Ссылка результата не принадлежит заданию')
        return JobResultRef(**value)

    def result(self):
        value = self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/result')
        if value.get('revision') != self.revision or value.get('manifest', {}).get('name') != self.job_id:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Результат не принадлежит закреплённой ревизии')
        return value

    def calendar_outputs(self, *, offset=0, limit=50):
        page = self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/calendar/outputs',
                                    params={'offset': offset, 'limit': limit})
        if page.get('revision') != self.revision:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Список расписаний принадлежит другой ревизии')
        return page

    def calendar(self, *, step=None, variant=None, start_s=None, end_s=None, offset=0, limit=100):
        params = {'step': step, 'variant': variant, 'start_s': start_s, 'end_s': end_s, 'offset': offset, 'limit': limit}
        page = self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/calendar',
                                    params={k:v for k,v in params.items() if v is not None})
        self._verify_source(page,step,variant)
        return page

    def _verify_source(self, page, step, variant):
        source = page.get('source', {})
        if (source.get('revision') != self.revision or source.get('job') != self.job_id
                or source.get('step') != step or source.get('variant') != variant):
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Расписание не совпадает с выбранным выходом')

    def export_schedule(self, branch_id, *, step=None, variant=None, changes=(), movable=None) -> bytes:
        """Return the whole selected schedule as JSON, including any supplied draft edits."""
        reply = self.client._request('POST', '/jobs/' + _identifier(self.job_id) + '/calendar/file',
            body=dict(branch=branch_id, step=step, variant=variant, changes=list(changes), movable=movable))
        self._verify_source(reply,step,variant)
        return reply['content'].encode('utf-8')

    def import_schedule(self, branch_id, base_revision, name, content: bytes, *, step=None, variant=None, request_key=None):
        """Create a branch revision based on this job. The server verifies the schedule against its own inputs."""
        from planner.domain.plans.exchange import MAX_SCHEDULE_BYTES
        if not isinstance(content, bytes) or len(content) > MAX_SCHEDULE_BYTES:
            raise RemoteError('REMOTE_INPUT_INVALID', 'Нужен файл расписания JSON до 4 МиБ')
        return self.client._request('POST', '/branches/' + _identifier(branch_id) + '/calendar',
            body=dict(base_revision=base_revision, job=self.job_id, step=step, variant=variant,
                      name=name, content=content.decode('utf-8')), request_key=_request_key(request_key))

    def read_value(self, path, *, step=None):
        """Read one recorded scalar and its publication identity without rerunning the model."""
        value = self.client._request('GET', '/jobs/' + _identifier(self.job_id) + '/value',
                                     params={'path': path, **({'step': step} if step is not None else {})})
        if (value.get('revision') != self.revision or value.get('job_id') != self.job_id
                or value.get('path') != path or value.get('step') != step or 'value' not in value):
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Поле не принадлежит выбранному результату')
        return value

    def to_dict(self):
        return {'project_id': self.client.project_id, 'job_id': self.job_id,
                'revision': self.revision, 'request_key': self.request_key}


class RemotePlanner:
    """Use a project-scoped token. All computations remain on the server's queue.

    The optional transport is useful for embedding/testing; TLS verification is
    enabled by default. A configured SSLContext can trust an installation's CA.
    """

    def __init__(self, base_url, *, project_id, token, allow_insecure=False, timeout=10.,
                 transport=None, ssl_context=None):
        if not isinstance(base_url, str):
            raise RemoteError('REMOTE_URL_INVALID', 'Нужен URL сервера')
        try:
            parsed = urlsplit(base_url)
            port = parsed.port
        except ValueError as error:
            raise RemoteError('REMOTE_URL_INVALID', 'Проверьте адрес сервера и номер порта') from error
        if (parsed.scheme not in {'https', 'http'} or not parsed.hostname or port == 0 or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.scheme == 'http' and not allow_insecure):
            raise RemoteError('REMOTE_URL_INVALID', 'Нужен HTTPS URL сервера; локальный HTTP разрешается явно')
        if not isinstance(token, str) or not token or not token.isascii() or len(token) > 256 or '\r' in token or '\n' in token:
            raise RemoteError('REMOTE_INPUT_INVALID', 'Нужен отдельный токен проекта')
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise RemoteError('REMOTE_INPUT_INVALID', 'Нужен конечный положительный timeout')
        try:
            import httpx
        except ModuleNotFoundError as error:
            raise ImportError(f"{error_code('REMOTE_CLIENT_DEPENDENCY_MISSING')}: Установите asc-mission-planner[remote] для удалённого клиента") from error
        self.project_id, self.base_url, self.timeout = _identifier(project_id), base_url.rstrip('/'), float(timeout)
        self._httpx = httpx
        self._http = httpx.Client(headers={'Authorization': 'Bearer ' + token}, timeout=self.timeout,
            follow_redirects=False, transport=transport, verify=ssl_context if ssl_context is not None else True, trust_env=False)

    def __repr__(self):
        return f'RemotePlanner({self.base_url!r}, project_id={self.project_id!r})'

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def _request(self, method, suffix, *, body=None, params=None, request_key=None, timeout=None):
        headers = {}
        if body is not None:
            try:
                body = json.dumps(body, allow_nan=False, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                headers['Content-Type'] = 'application/json'
            except (TypeError, ValueError) as error:
                raise RemoteError('REMOTE_INPUT_INVALID', 'Параметры должны быть переносимым конечным JSON') from error
        if request_key is not None and (not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            raise RemoteError('REMOTE_INPUT_INVALID', 'Некорректный Idempotency-Key')
        url = self.base_url + '/api/v1/projects/' + self.project_id + suffix
        if request_key is not None:
            headers['Idempotency-Key'] = request_key
        attempts = 2 if request_key is not None else 1
        for attempt in range(attempts):
            try:
                response = self._http.request(method, url, content=body, params=params, headers=headers,
                    timeout=min(self.timeout, timeout) if timeout is not None else self.timeout)
                break
            except self._httpx.TransportError as error:
                if attempt + 1 == attempts:
                    raise RemoteError('REMOTE_UNAVAILABLE', 'Ответ сервера не получен; повторите ту же команду с сохранённым ключом',
                                      request_key=request_key) from error
        return self._response(response, request_key)

    @staticmethod
    def _response(response, request_key=None):
        try:
            value = response.json()
        except ValueError as error:
            raise RemoteError('REMOTE_RESPONSE_INVALID', 'Сервер вернул ответ без JSON', request_key=request_key) from error
        if not isinstance(value, dict):
            raise RemoteError('REMOTE_RESPONSE_INVALID', 'Ожидался JSON object', request_key=request_key)
        if not 200 <= response.status_code < 300:
            code = value.get('code') or value.get('error_code') or '1003_REMOTE_HTTP_ERROR'
            details = dict(status_code=response.status_code, response=value, request_key=request_key)
            if code == '0000_EXTERNAL_ERROR' and isinstance(value.get('details'), dict) and 'source_code' in value['details']:
                details['source_code'] = value['details']['source_code']
            raise RemoteError(code, value.get('message', 'Сервер отклонил запрос'), **details)
        return value

    def upload_file(self, path, *, filename=None, replace=None, media_type='application/octet-stream'):
        """Upload a file under a project name. Pass its previous ArtifactRef to replace it."""
        from planner.domain import ArtifactRef
        from planner.storage.local_project_store import artifact_reference
        params = {'filename': Path(path).name if filename is None else filename}
        if replace is not None:
            if not isinstance(replace, ArtifactRef):
                raise RemoteError('REMOTE_INPUT_INVALID', 'Для замены передайте результат прежней загрузки')
            params['replace_sha256'] = replace.sha256
        with Path(path).open('rb') as source:
            params['size_bytes'] = size = os.fstat(source.fileno()).st_size
            checksum = hashlib.file_digest(source, 'sha256').hexdigest()
            ref = artifact_reference(checksum, size, role='project-input', media_type=media_type)
            for attempt in range(2):
                source.seek(0)
                try:
                    response = self._http.put(self.base_url + '/api/v1/projects/' + self.project_id + '/inputs/' + checksum,
                        params=params, headers={'Content-Type': media_type, 'Content-Length': str(size)}, content=source)
                    break
                except self._httpx.TransportError as error:
                    if attempt:
                        raise RemoteError('REMOTE_UNAVAILABLE', 'Не получено подтверждение загрузки файла', sha256=checksum) from error
        if self._response(response) != ref.to_dict():
            raise RemoteError('REMOTE_RESPONSE_INVALID', 'Сервер вернул другую идентичность файла')
        return ref

    def inputs(self, *, after='', limit=25):
        return self._request('GET', '/inputs', params={'after': after, 'limit': limit})

    def revision(self, branch_id='main', *, revision=None):
        return self._request('GET', '/branches/' + _identifier(branch_id),
                             params={'revision': revision} if revision is not None else None)

    def published_revision(self, revision, *, graph=None):
        """Read this project's publication at the selected revision, using the current grant."""
        return self._request('GET', '/published/' + _identifier(revision),
                             params={'graph': graph} if graph is not None else {})

    def branches(self, *, after='', limit=30):
        return self._request('GET', '/branches', params={'after': after, 'limit': limit})

    def history(self, revision, *, limit=20):
        return self._request('GET', '/revisions/' + _identifier(revision) + '/history', params={'limit': limit})

    def compare_revisions(self, before, after, *, offset=0, limit=25):
        return self._request('GET', '/compare', params={'before': before, 'after': after, 'offset': offset, 'limit': limit})

    def fork(self, revision, branch_id, *, request_key=None):
        return self._request('POST', '/branches', body={'revision': revision, 'branch_id': _identifier(branch_id)},
                             request_key=request_key)

    def copy_project(self, revision, title, *, request_key=None):
        """Create an independent private project from a permitted revision of this source."""
        return self._request('POST', '/forks', body={'revision': revision, 'title': title},
                             request_key=_request_key(request_key))

    def propose(self, branch, revision, title, *, request_key=None):
        return self._request('POST', '/reviews', body={'branch': branch, 'revision': revision, 'title': title},
                             request_key=_request_key(request_key))

    def reviews(self, *, offset=0, limit=25):
        return self._request('GET', '/reviews', params={'offset': offset, 'limit': limit})

    def review(self, identity):
        return self._request('GET', '/reviews/' + _identifier(identity))

    def configure(self, branch_id, base_revision, entity, *, source_text=None, source_origin=None, bindings=None, json_origin=None, request_key=None):
        return self._request('POST', '/branches/' + _identifier(branch_id) + '/configure',
                             body={'base_revision': base_revision, 'entity': entity, 'source_text': source_text,
                                   **({'bindings':bindings} if bindings is not None else {}),
                                   **({'json_origin':json_origin} if json_origin is not None else {}),
                                   **({'source_origin': source_origin} if source_origin is not None else {})},
                             request_key=request_key)

    def revise_calendar(self, branch_id, base_revision, job_id, name, changes, *, step=None, variant=None, request_key=None):
        return self._request('POST', '/branches/' + _identifier(branch_id) + '/calendar',
                             body={'base_revision': base_revision, 'job': job_id, 'step': step, 'variant': variant,
                                   'name': name, 'changes': changes}, request_key=request_key)

    def workflow(self, branch_id, object_name, *, revision=None):
        value = self._request('GET', '/branches/' + _identifier(branch_id) + '/workflow',
            params={'object_name': object_name, **({'revision': revision} if revision is not None else {})})
        if value.get('object_name') != object_name or revision is not None and value.get('revision') != revision:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Исходник не соответствует выбранному графу или ревизии')
        return value

    def open_workspace(self, branch_id, revision, *, graph_name='', prepared_object=None):
        value = self._request('POST', '/workspaces', body={'branch_id': _identifier(branch_id), 'revision': revision,
            'graph_name': graph_name, **({'prepared_object': prepared_object} if prepared_object is not None else {})})
        if value.get('project_id') != self.project_id or value.get('branch_id') != branch_id:
            raise RemoteError('REMOTE_WORKSPACE_MISMATCH', 'Получена рабочая область другого проекта или ветви')
        return WorkspaceHandle(self, _identifier(value.get('id'), response=True), branch_id)

    def _submit_job(self, path, body, request_key):
        RemoteError.require_client()
        key = _request_key(request_key)
        receipt = self._request('POST', path, body=body, request_key=key)
        if 'revision' in body and receipt.get('revision') != body['revision']:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Задание относится к другой ревизии', request_key=key)
        return self._job_handle(receipt, key)

    def submit(self, branch_id, revision, operation, object_name, *, attributes=None, request_key=None, environment=None):
        if attributes is not None and not isinstance(attributes, dict):
            raise RemoteError('REMOTE_INPUT_INVALID', 'attributes должен быть JSON object')
        return self._submit_job('/branches/' + _identifier(branch_id) + '/jobs',
            {'revision': revision, 'operation': operation, 'object_name': object_name, 'attributes': attributes or {},
             **({'environment': environment} if environment is not None else {})}, request_key)

    def submit_pipeline(self, branch_id, revision, pipeline_name, *, bindings=None, compute_budget=None, request_key=None, environment=None, execution_kind='worker'):
        if execution_kind not in ('worker','trainer'):
            raise RemoteError('REMOTE_INPUT_INVALID','Для графа выберите очередь worker или trainer')
        attributes = {'bindings': bindings or {}}
        if compute_budget is not None:
            attributes['compute_budget'] = compute_budget
        operation='run_training_pipeline' if execution_kind=='trainer' else 'run_pipeline'
        return self.submit(branch_id, revision, operation, pipeline_name, attributes=attributes,
                           request_key=request_key, environment=environment)

    def population(self, branch_id, revision, pipeline_name, *, variables, metrics, initial, generations=1,
                   execution_kind='worker', compute_budget=None, environment=None):
        """Create an external L1 controller. Submission starts when its async iterator is consumed."""
        from planner.client.population import Population
        RemoteError.require_client()
        return Population(self, branch_id, revision, pipeline_name, variables=variables, metrics=metrics,
                          initial=initial, generations=generations, execution_kind=execution_kind,
                          compute_budget=compute_budget, environment=environment)

    def environments(self):
        return self._request('GET', '/environments')['environments']

    def catalogue(self, environment_id):
        return self._request('GET', '/environments/' + _identifier(environment_id) + '/catalogue')

    def job(self, job_id):
        state = self._request('GET', '/jobs/' + _identifier(job_id))
        if state.get('id') != job_id:
            raise RemoteError('REMOTE_REVISION_MISMATCH', 'Сервер вернул другое задание')
        return JobHandle(self, job_id, _identifier(state.get('revision'), response=True))

    def _job_handle(self, receipt, key):
        return JobHandle(self, _identifier(receipt.get('job_id'), response=True),
                         _identifier(receipt.get('revision'), response=True), key)

    def recover_submission(self, request_key):
        """Find an accepted request without resubmitting or reconstructing its old inputs."""
        value = self._request('GET', '/submissions', params={'request_key': request_key})
        return self._job_handle(value, request_key)

    def events(self, *, after=0, limit=100):
        return self._request('GET', '/events', params={'after': after, 'limit': limit})


@dataclass(frozen=True)
class WorkspaceHandle:
    """Address a personal workspace. File versions and project revisions are supplied explicitly."""

    client: RemotePlanner = field(repr=False, compare=False)
    workspace_id: str
    branch_id: str

    @property
    def _base(self):
        return '/workspaces/' + _identifier(self.workspace_id)

    def _write(self, path, body, key):
        return self.client._request('POST', self._base + path, body=body,
                                    request_key=_request_key(key))

    def state(self):
        state = self.client._request('GET', self._base)
        if (state.get('id'), state.get('project_id'), state.get('branch_id')) != (
                self.workspace_id, self.client.project_id, self.branch_id):
            raise RemoteError('REMOTE_WORKSPACE_MISMATCH', 'Ответ не принадлежит выбранной рабочей области')
        return state

    def read_file(self, path):
        return self.client._request('GET', self._base + '/file', params={'path': path})

    def save_files(self, version, changes, *, request_key=None):
        """Publish one private Git edit. A null file value deletes that path."""
        return self._write('/files', {'version': version, 'changes': changes}, request_key)

    def draft(self, request_id):
        return self.client._request('GET', self._base + '/drafts/' + _identifier(request_id))

    def validate(self, version, base_revision, *, bindings=None):
        return self.client._request('POST', self._base + '/validate', body={
            'version': version, 'base_revision': base_revision, 'bindings': {} if bindings is None else bindings})

    def apply_workflow(self, version, base_revision, graph_name, *, bindings=None, request_key=None):
        return self._write('/apply', {'version': version, 'base_revision': base_revision, 'graph_name': graph_name,
                                      'bindings': {} if bindings is None else bindings}, request_key)

    def preview_merge(self, version, target_revision, target_graph, *, request_key=None):
        return self._write('/merges', {'version': version, 'target_revision': target_revision,
                                      'target_graph': target_graph}, request_key)

    def merge_file(self, merge_id, path):
        return self.client._request('GET', self._base + '/merges/' + _identifier(merge_id) + '/file',
                                    params={'path': path})

    def apply_merge(self, version, merge_id, resolutions, *, request_key=None):
        return self._write('/merges/' + _identifier(merge_id) + '/apply',
                           {'version': version, 'resolutions': resolutions}, request_key)

    def apply_script(self, version, base_revision, name, configuration, *, request_key=None):
        """Freeze explicitly listed files and the RunScript contract without executing them."""
        return self._write('/scripts', {'version': version, 'base_revision': base_revision, 'name': name,
                                        'configuration': configuration}, request_key)

    def generator(self, base_revision, object_name):
        return self.client._request('GET', self._base + '/generator',
                                    params={'base_revision': base_revision, 'object_name': object_name})

    def preview_preparation(self, version, base_revision, job_id, output_name, *, request_key=None):
        return self._write('/preparations', {'version': version, 'base_revision': base_revision,
                                            'job_id': job_id, 'output_name': output_name}, request_key)

    def accept_preparation(self, version, preview_id, *, request_key=None):
        return self._write('/preparations/' + _identifier(preview_id) + '/apply', {'version': version}, request_key)

    def submit_pipeline(self, version, *, bindings=None, compute_budget=None, environment=None, request_key=None):
        """Enqueue the accepted workspace graph; the coordinator pins the revision and code."""
        return self.client._submit_job(self._base + '/jobs', {'version': version, 'bindings': {} if bindings is None else bindings,
                                      'budget': compute_budget, 'environment': environment}, request_key)

    def submit_script(self, version, script_request, *, compute_budget=None, environment, request_key=None):
        return self.client._submit_job(self._base + '/scripts/jobs', {'version': version, 'script_request': script_request,
                                             'budget': compute_budget, 'environment': environment}, request_key)
