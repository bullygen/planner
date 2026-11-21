"""Select a recorded scalar from a published result, without loading external payloads."""

import re

from aps_app.projects.access import pointer
from planner.errors import PlannerError
from planner.runtime.pipelines import FORMAT as PIPELINE_RESULT


def recorded_value(project, publications, result, *, operation, step, path):
    if not isinstance(path, str) or len(path) > 1024:
        raise PlannerError('RUN_PATH_INVALID', 'Нужен JSON Pointer длиной до 1024 символов')
    try:
        parts = pointer(path)
    except PlannerError as error:
        raise PlannerError('RUN_PATH_INVALID', 'Некорректный JSON Pointer поля результата') from error
    if len(parts) > 64:
        raise PlannerError('RUN_PATH_INVALID', 'Путь результата глубже 64 полей')
    if result is None or result.name not in publications:
        raise PlannerError('RUN_OUTPUT_UNAVAILABLE', 'У задания нет опубликованного объекта результата')
    owner = result
    if step is None:
        value = result.to_dict()
    else:
        if operation not in {'run_pipeline', 'run_training_pipeline'} or getattr(result, 'format_id', None) != PIPELINE_RESULT:
            raise PlannerError('RUN_STEP_UNAVAILABLE', 'Задание не содержит записанного результата графа')
        if 'data' in (result.payload_refs or {}):
            raise PlannerError('RUN_FIELD_EXTERNAL', 'Запись шагов находится во внешнем артефакте результата')
        row = result.data.get('steps', {}).get(step)
        if not row or row.get('status') != 'COMPLETE' or 'output' not in row:
            raise PlannerError('RUN_STEP_UNAVAILABLE', 'У этого шага нет завершённого выхода')
        output = row['output']
        if 'value' in output:
            value = output['value']
        else:
            name = output.get('name')
            if name not in publications:
                raise PlannerError('RUN_OUTPUT_UNAVAILABLE', 'Отсутствует опубликованная версия выхода шага')
            owner = project.get_item(name)
            if type(owner).__name__ != output.get('type') or owner.fingerprint() != output.get('fingerprint'):
                raise PlannerError('RUN_OUTPUT_MISMATCH', 'Опубликованный объект не совпал с записанным выходом шага')
            value = owner.to_dict()
    for key in parts:
        if isinstance(value, dict) and key in value:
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
    return {'step': step, 'path': path, 'value': value, 'object_name': owner.name,
            'publication_sha256': publications[owner.name]}
