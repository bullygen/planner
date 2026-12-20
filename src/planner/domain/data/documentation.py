"""Один источник описаний полей для pdoc и соседней справки в JSON редакторе."""

import ast
import sys
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def model_field_descriptions():
    """Стандартные attribute docstrings читаются как данные, без import/exec из проекта."""
    from planner.domain import DOMAIN_TYPES
    local = {}
    paths = {Path(sys.modules[cls.__module__].__file__) for cls in DOMAIN_TYPES}
    nodes = (node for path in paths for node in ast.parse(path.read_text()).body)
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
        fields = {"name": "Имя объекта в проекте. Для изменённой копии выберите новое имя.",
                  "isactive": "Указывает, активен ли объект. Обязательность цели и доступность прибора задаются отдельно.",
                  "items": "Вложенные объекты, доступные по имени."}
        for base in reversed(cls.__mro__):
            fields.update(local.get(base.__name__, {}))
        result[cls.__name__] = fields
    return result


def section(owner, prefix, *, domains=(), formats=(), layer, guide, fields):
    """Развернуть описания соседних полей, сохранив явную область применимости."""
    rows = []
    for key, (description, unit) in fields.items():
        path = (prefix + "." + key).strip(".")
        rows.append({"owner": owner, "path": path.split(".") if path else [],
                     "domains": list(domains), "formats": list(formats), "layer": layer, "guide": guide,
                     "description": description, "unit": unit})
    return rows
