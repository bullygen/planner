"""Validate declared script products again on the trusted collector side."""

import json

from aps_app.scripts.spec import RESULT, validate_json_output, validate_spec
from planner.domain import DataProduct
from planner.errors import PlannerError


def validate_result(result, subject, attributes, context):
    spec = validate_spec(subject, context).data
    logical = context.materialize(result)
    expected = {'exit_code': 0, 'code_ref': spec['code_ref'], 'entrypoint': spec['entrypoint'],
                'seed': spec['seed'], 'outputs': list(spec['outputs']), 'network': 'none'}
    if (not isinstance(logical, DataProduct) or logical.format_id != RESULT or logical.data != expected
            or type(logical.data.get('exit_code')) is not int
            or set(logical.artifacts) != set(spec['outputs']) | {'log/stdout', 'log/stderr'}):
        raise PlannerError('SCRIPT_OUTPUT_INVALID', 'Результат не соответствует закреплённому объявлению')
    store, project = context.artifact_store, context.project.name
    for name, row in spec['outputs'].items():
        ref = logical.artifacts[name]
        if ref.size_bytes > row['max_bytes'] or ref.media_type != row['media_type'] or ref.role != 'script-output':
            raise PlannerError('SCRIPT_OUTPUT_LIMIT', 'Выход не соответствует объявленным размеру/формату', output=name)
        if row['media_type'] == 'application/json':
            validate_json_output(json.loads(store.read_artifact(project, ref)), row['json_schema'])
    logs = [logical.artifacts['log/' + name] for name in ('stdout', 'stderr')]
    if sum(ref.size_bytes for ref in logs) > spec['log_bytes'] or any(ref.role != 'script-log' or ref.media_type != 'text/plain' for ref in logs):
        raise PlannerError('SCRIPT_LOG_LIMIT', 'Журнал превышает закреплённый предел')


def copy_logs(work, directory, *, maximum=4 * 1024**2):
    from aps_app.jobs.offline.bundle import regular_path
    remaining = maximum
    # Invoked only after stop proof. Known names and no-follow checks prevent
    # user-created links from becoming reads of coordinator files.
    with (directory / 'worker.log').open('ab') as output:
        for name in ('stdout', 'stderr'):
            path = work / 'run/script' / (name + '.log')
            if not path.exists() and not path.is_symlink():
                continue
            source = regular_path(work, 'run/script/' + name + '.log')
            output.write(('\n[' + name + ']\n').encode())
            with source.open('rb') as stream:
                while remaining:
                    block = stream.read(min(65536, remaining))
                    if not block:
                        break
                    output.write(block)
                    remaining -= len(block)
