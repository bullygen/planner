"""Один источник описаний полей для pdoc и соседней справки в JSON редакторе."""

import ast
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def model_field_descriptions():
    """Стандартные attribute docstrings читаются как данные, без import/exec из проекта."""
    from mission_planner.domain import DOMAIN_TYPES, models, data, mission, simulation
    local = {}
    nodes = [node for module in (models, data, mission, simulation) for node in ast.parse(Path(module.__file__).read_text()).body]
    for node in nodes:
        if not isinstance(node, ast.ClassDef):
            continue
        descriptions = {}
        for index, item in enumerate(node.body[:-1]):
            if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
                continue
            following = node.body[index + 1]
            if isinstance(following, ast.Expr) and isinstance(following.value, ast.Constant) and isinstance(following.value.value, str):
                descriptions[item.target.id] = following.value.value
        local[node.name] = descriptions
    result = {}
    for cls in DOMAIN_TYPES:
        fields = {"name": "Уникальное имя MSB объекта; новая сохраняемая версия получает новое имя.",
                  "isactive": "Флаг активности MSB; не заменяет optional цели или availability физического прибора.",
                  "items": "Именованная коллекция вложенных MSB объектов."}
        for base in reversed(cls.__mro__):
            fields.update(local.get(base.__name__, {}))
        result[cls.__name__] = fields
    return result
