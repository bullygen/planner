"""RunScript is an ordinary MSB operation in the application provider namespace."""

import json
import os
import selectors
import signal
import subprocess
import sys
import time
from dataclasses import replace

from aps_app import __version__
from aps_app.jobs import SCRIPT_EXECUTORS
from aps_app.projects.code.preparation.generator_inputs import verify
from aps_app.jobs.offline.bundle import regular_path, verify_reference
from aps_app.jobs.offline.isolation import script_context
from aps_app.jobs.queue.disk_usage import measure
from aps_app.scripts.bundle import validate_declared_code
from aps_app.scripts.collection import validate_result
from aps_app.scripts.spec import (
    RESULT,
    load_bundle,
    reference,
    validate_json_output,
    validate_spec,
)
from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.operations.contracts import planning_contracts
from planner.operations.workflow import PlannerOperation
from planner.runtime.extensions import ApplicationPlugin
from planner.storage.local_project_store import atomic_json


def requirements(subject, attributes, context):
    return script_requirements(validate_spec(subject, context).data, context)


def script_requirements(value, context, *, bundle=None):
    result = {'disk_bytes': value['disk_bytes'], 'disk_policy': 'monitored'}
    if context is not None and context.artifact_store is not None:
        execution = verify(context.artifact_store, context.project.name, value, bundle=bundle)
        if execution is not None:
            result['environment_digest'] = execution['runtime_digest']
    return result


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=5)


class RunScript(PlannerOperation):
    """Исполнить явно заданный Python-файл в одном изолированном задании."""
    OPERATION = 'run_script'

    def _run_script_dataproduct(self, obj, attributes):
        runtime = script_context()
        value = validate_spec(obj, self.planner).data
        manifest = load_bundle(self.planner.artifact_store, self.planner.project.name, value['code_ref'])
        from aps_app.jobs.execution.receipt import require_environment
        environment = runtime['request'].get('provenance', {}).get('environment') or {}
        require_environment(script_requirements(value, self.planner, bundle=manifest),
            environment.get('manifest_digest'))
        inputs_root = runtime['input_root']
        if runtime['sandbox']:
            from aps_app.scripts.bundle import stage_code
            stage_code(inputs_root, self.planner.artifact_store, self.planner.project.name, value)
        for name, raw in manifest['files'].items():
            from planner.storage.local_project_store import file_digest
            path = regular_path(inputs_root / 'code', name)
            ref = reference(raw)
            if path.stat().st_size != ref.size_bytes or file_digest(path) != ref.sha256:
                raise PlannerError('SCRIPT_CODE_CHANGED', 'Файл кода не соответствует закреплённому bundle')
        root = self.planner.run_directory / 'script'
        root.mkdir()
        outputs = root / 'outputs'
        outputs.mkdir()
        for row in value['outputs'].values():
            (outputs / row['path']).parent.mkdir(parents=True, exist_ok=True)
        def verified(ref):
            return str(verify_reference(inputs_root / 'artifacts', reference(ref)))

        results = {}
        for name, result in obj.provenance.get('results', {}).items():
            paths = {ref['sha256']: verified(ref) for ref in result['payloads']}
            results[name] = {**result, 'payloads': paths}
        context = {'format_id': 'aps-script-context-1.0', 'job_id': runtime['request']['job_id'],
            'project_id': self.planner.project.name, 'data_root': str(runtime['work_root'] / 'data'),
            'code_directory': str(inputs_root / 'code'), 'entrypoint': value['entrypoint'], 'argv': value['argv'],
            'seed': value['seed'], 'run_directory': str(self.planner.run_directory),
            'compute_budget': runtime['request']['attributes']['compute_budget'],
            'input_refs': value['inputs'],
            'inputs': {name: verified(ref) for name, ref in value['inputs'].items()}, 'results': results,
            'outputs': {name: str(outputs / row['path']) for name, row in value['outputs'].items()}}
        environment = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR',
            'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS', 'CUDA_VISIBLE_DEVICES') if key in os.environ}
        environment.update(value['environment'])
        environment.update(HOME=str(root), APS_JOB_ID=context['job_id'], APS_SCRIPT_CONTEXT=str(root / 'context.json'),
                           PYTHONDONTWRITEBYTECODE='1', MPLCONFIGDIR=str(root / 'matplotlib'))
        command = [sys.executable, '-I', '-B', '-u', '-m', 'aps_app.scripts.child', '--context', str(root / 'context.json')]
        if runtime['sandbox']:
            scratch = root / 'tmp'
            scratch.mkdir(mode=0o700)
            context.update(run_directory=str(scratch), data_root=str(scratch / 'data'))
            environment.update(HOME=str(scratch), TMPDIR=str(scratch), MPLCONFIGDIR=str(scratch / 'matplotlib'),
                               OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
            command.extend(['--sandbox-parent', str(os.getpid()), '--disk-bytes', str(value['disk_bytes'])])
        atomic_json(root / 'context.json', context)
        process = subprocess.Popen(command, cwd=outputs, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        streams, written = {}, 0
        next_check = 0.
        try:
            with selectors.DefaultSelector() as selector:
                for name, pipe in [('stdout', process.stdout), ('stderr', process.stderr)]:
                    streams[name] = (root / (name + '.log')).open('xb')
                    selector.register(pipe, selectors.EVENT_READ, name)
                while True:
                    if self.planner.control:
                        self.planner.control()
                    finished = not selector.get_map() and process.poll() is not None
                    if runtime['sandbox'] and (finished or time.monotonic() >= next_check):
                        if measure([root], limit=value['disk_bytes'])['over_limit']:
                            raise PlannerError('JOB_DISK_LIMIT', 'Программа превысила лимит места на диске')
                        next_check = time.monotonic() + .1
                    if finished:
                        break
                    for key, _ in selector.select(.1):
                        chunk = os.read(key.fileobj.fileno(), 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        remaining = max(0, value['log_bytes'] - written)
                        streams[key.data].write(chunk[:remaining])
                        written += len(chunk)
                        if written > value['log_bytes']:
                            raise PlannerError('SCRIPT_LOG_LIMIT', 'Скрипт превысил общий предел stdout/stderr')
        finally:
            stop(process)
            for stream in streams.values():
                stream.close()
            process.stdout.close()
            process.stderr.close()
        if runtime['sandbox'] and process.returncode == 126:
            raise PlannerError('SCRIPT_ISOLATION_REQUIRED', 'Проверьте поддержку Landlock и libseccomp на сервере')
        if process.returncode != 0:
            raise PlannerError('SCRIPT_EXIT_NONZERO', 'Скрипт завершился с ошибкой', exit_code=process.returncode)
        artifacts = {}
        for name, row in value['outputs'].items():
            path = regular_path(outputs, row['path'])
            if path.stat().st_size > row['max_bytes']:
                raise PlannerError('SCRIPT_OUTPUT_LIMIT', 'Выход превышает объявленный размер', output=name)
            if row['media_type'] == 'application/json':
                validate_json_output(json.loads(path.read_bytes()), row['json_schema'])
            artifacts[name] = self.planner.artifact_store.put_artifact_file(self.planner.project.name, path,
                role='script-output', media_type=row['media_type'])
        for name in ('stdout', 'stderr'):
            artifacts['log/' + name] = self.planner.artifact_store.put_artifact_file(self.planner.project.name,
                root / (name + '.log'), role='script-log', media_type='text/plain')
        return self.keep(DataProduct(name='script-result', format_id=RESULT, artifacts=artifacts,
            data={'exit_code': 0, 'code_ref': value['code_ref'], 'entrypoint': value['entrypoint'], 'seed': value['seed'],
                'outputs': list(value['outputs']), 'network': value['network']},
            provenance={'job_id': context['job_id'], 'script_fingerprint': obj.fingerprint(), 'scientific_validation': 'not_performed'}))


def application_plugin():
    from planner.ports.operation import OperationDescriptor
    base = next((item for item in planning_contracts() if item.operation == 'run_script'), None)
    if base is None or not hasattr(OperationDescriptor, 'execution_requirements'):
        raise PlannerError('PLUGIN_CORE_INTERFACE_UNSUPPORTED', 'Установите planner wheel из той же поставки, что aps-app с RunScript')
    executor = os.environ.get('APS_SCRIPT_EXECUTOR', 'podman')
    if executor not in SCRIPT_EXECUTORS:
        raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Для APS_SCRIPT_EXECUTOR укажите sandbox, podman или docker')
    descriptor = replace(base, provider_id='aps.scripts', provider_version=__version__,
        schema_id='aps.scripts/run_script/1.0', request_validator=validate_declared_code,
        result_validator=validate_result,
        resource_requirements={'executor': executor}, requirements_provider=requirements,
        capabilities={'standalone_job': True, 'collector_validation': True},
        presentation={'title': 'Пользовательская программа', 'group': 'code', 'render_hints': ['json']})
    return ApplicationPlugin(name='aps.scripts', version=__version__, operations=((RunScript, descriptor),))
