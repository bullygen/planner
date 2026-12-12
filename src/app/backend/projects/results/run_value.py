"""Select a recorded scalar from a published result, without loading external payloads."""

import re

from aps_app.projects.access import pointer
from planner.errors import PlannerError
from planner.domain.jobs.run_outputs import recorded_output


def recorded_value(project, publications, result, *, operation, step, path):
    if not isinstance(path, str) or len(path) > 1024:
        raise PlannerError('RUN_PATH_INVALID', 'Нужен JSON Pointer длиной до 1024 символов')
    try:
        parts = pointer(path)
    except PlannerError as error:
        raise PlannerError('RUN_PATH_INVALID', 'Некорректный JSON Pointer поля результата') from error
    if len(parts) > 64:
        raise PlannerError('RUN_PATH_INVALID', 'Путь результата глубже 64 полей')
    owner, selected = recorded_output(project, publications, result, operation=operation, step=step)
    value = selected.to_dict() if hasattr(selected, 'to_dict') else selected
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
