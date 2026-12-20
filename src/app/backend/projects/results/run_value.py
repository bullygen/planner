"""Select a recorded scalar from a published result, without loading external payloads."""

import re

from aps_app.projects.access import pointer

from planner.domain.jobs.run_outputs import recorded_output
from planner.errors import PlannerError


def recorded_value(project, publications, result, *, operation, step, path):
    owner, selected = recorded_output(project, publications, result, operation=operation, step=step)
    value = selected.to_dict() if hasattr(selected, 'to_dict') else selected
    origin = {'step': step, 'object_name': owner.name, 'publication_sha256': publications[owner.name],
              'type': type(owner).__name__, 'format_id': getattr(owner, 'format_id', None)}
    if path is None:
        # Discovery reads the published projection. A failed step may belong to a completed queue job.
        body = value if isinstance(value, dict) else {}
        units = body.get('metric_units')
        metrics = {'/metrics/' + name.replace('~', '~0').replace('/', '~1'): unit
                   for name, unit in units.items() if isinstance(unit, str)} if isinstance(units, dict) else {}
        steps = {}
        if step is None and operation in ('run_pipeline', 'run_training_pipeline') and isinstance(body.get('data'), dict):
            steps = {k: {'status': v.get('status'), 'error': str(v.get('error') or '')[:256]}
                     for k, v in body['data'].get('steps', {}).items()}
        return origin | {'metrics': metrics, 'steps': steps}
    if not isinstance(path, str) or len(path) > 1024:
        raise PlannerError('RUN_PATH_INVALID', 'Нужен JSON Pointer длиной до 1024 символов')
    try:
        parts = pointer(path)
    except PlannerError as error:
        raise PlannerError('RUN_PATH_INVALID', 'Некорректный JSON Pointer поля результата') from error
    if len(parts) > 64:
        raise PlannerError('RUN_PATH_INVALID', 'Путь результата глубже 64 полей')
    unit = time_scale = None
    for i, key in enumerate(parts):
        if isinstance(value, dict) and key in value:
            if isinstance(value.get('time_scale'), str):
                time_scale = value['time_scale']
            if key == 'value':
                unit = value.get('unit')
            elif key in ('metrics', 'telemetry') and i + 1 < len(parts):
                units = value.get('metric_units' if key == 'metrics' else 'telemetry_units')
                if isinstance(units, dict):
                    unit = units.get(parts[i + 1])
            references = value.get('payload_refs')
            if ('type' in value and isinstance(references, dict) and key in references
                    and value[key] in ([], {})):
                raise PlannerError('RUN_FIELD_EXTERNAL', 'Содержимое поля закреплено внешним ArtifactRef')
            value = value[key]
        elif isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]{0,15}', key) and int(key) < len(value):
            value = value[int(key)]
        else:
            raise PlannerError('RUN_FIELD_NOT_FOUND', 'Поле отсутствует в записанном выходе')
    if isinstance(value, (list, dict)) or isinstance(value, str) and len(value.encode()) > 4096:
        raise PlannerError('RUN_FIELD_LIMIT', 'Выберите отдельное скалярное поле до 4 KiB')
    return origin | {'path': path, 'value': value, 'time_scale': time_scale,
                     'unit': unit if isinstance(unit, str) else None, 'missing': value is None}
