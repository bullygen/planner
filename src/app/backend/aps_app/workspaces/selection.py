"""Validate an explicitly shared code-server range in a saved UTF-8 workspace file."""

import re
from planner.errors import PlannerError


def source_range(text, value):
    if not isinstance(value, dict) or set(value) != {'start', 'end'}:
        raise PlannerError('SELECTION_INVALID', 'Нужны начальная и конечная позиции')
    lines = re.split(r'\r\n|\r|\n', text)
    for point in (value['start'], value['end']):
        if (not isinstance(point, dict) or set(point) != {'line', 'character'}
                or any(type(n) is not int or n < 0 for n in point.values()) or point['line'] >= len(lines)):
            raise PlannerError('SELECTION_INVALID', 'Позиция вне исходного файла')
        encoded = lines[point['line']].encode('utf-16-le')
        offset = point['character'] * 2
        if offset > len(encoded) or (offset < len(encoded) and 0xdc00 <= int.from_bytes(encoded[offset:offset + 2], 'little') <= 0xdfff):
            raise PlannerError('SELECTION_INVALID', 'Позиция вне строки или внутри пары UTF-16')
    if (value['start']['line'], value['start']['character']) > (value['end']['line'], value['end']['character']):
        raise PlannerError('SELECTION_INVALID', 'Конечная позиция предшествует начальной')
    return value
