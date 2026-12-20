"""Каноническая идентичность данных с явно объявленными выносимыми полями."""

import hashlib
import json
from copy import deepcopy
from typing import Any

from planner.errors import PlannerError


def unique_object(pairs):
    """Reject repeated keys at any depth when used as json.loads object_pairs_hook."""
    row = dict(pairs)
    if len(row) != len(pairs):
        raise PlannerError('JSON_INVALID', 'Ключ JSON повторяется')
    return row


def json_bytes(value: Any) -> bytes:
    """Канонический JSON без NaN для переносимого содержания и hash."""
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    """SHA-256 байтов либо канонического JSON; не зависит от Python hash seed."""
    hasher = hashlib.sha256()
    for chunk in (value,) if isinstance(value, bytes) else iter_json_bytes(value):
        hasher.update(chunk)
    return hasher.hexdigest()


def iter_json_bytes(value: Any):
    """Те же канонические байты порциями, без полного JSON str и его bytes-копии.

    Буфер ограничен 64 Ki символов плюс один JSON token. Самое длинное строковое
    поле всё ещё обрабатывается стандартным encoder целиком.
    """
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    buffer, size = [], 0
    for token in encoder.iterencode(value):
        buffer.append(token)
        size += len(token)
        if size >= 65536:
            yield "".join(buffer).encode()
            buffer, size = [], 0
    if buffer:
        yield "".join(buffer).encode()


def schema_fields(value):
    """Opaque JSON fields: schemas and foreign simulator payloads are not MSB subgraphs.

    Это поля общих контрактов MSB. Имена внутри схем, в том числе content_fields,
    payload_refs и type, не запускают рекурсивную обработку артефактов.
    """
    kind = value.get("type")
    if not isinstance(kind, str):
        return ()
    return {"DataProduct": ("data_schema",), "RoutineDefinition": ("parameters_schema",),
            "EngineSpec": ("capabilities",), 'SimulatorRequestEnvelope': ('payload', 'options'),
            'SimulatorResultEnvelope': ('final_state',)}.get(kind, ())


def content_fields(value):
    """Локальные имена полей; декларация — данные, а не Python путь или программа."""
    fields = value.get("content_fields", [])
    if (not isinstance(fields, list) or any(not isinstance(key, str) or not key
            or key in {"content_fields", "payload_refs"} for key in fields)
            or len(fields) != len(set(fields))):
        raise PlannerError("PAYLOAD_DECLARATION_INVALID", "Некорректные content_fields")
    return fields


def content_identity(value):
    """Вместо тяжёлого поля — hash; размер/путь его копии не меняют смысл данных."""
    if isinstance(value, list):
        return [content_identity(item) for item in value]
    if not isinstance(value, dict):
        return value
    fields = content_fields(value)
    references = value.get("payload_refs", {})
    if fields and set(references) - set(fields):
        raise PlannerError("PAYLOAD_DECLARATION_INVALID", "Ссылка на необъявленное поле")
    opaque = schema_fields(value)
    result = {key: deepcopy(item) if key in opaque else content_identity(item) for key, item in value.items()
              if key not in fields and (key != "payload_refs" or not fields)}
    for field in fields:
        reference = references.get(field)
        if reference is not None:
            sha256 = reference["sha256"]
            if value.get(field) and digest(value[field]) != sha256:
                raise PlannerError("PAYLOAD_CONTENT_MISMATCH", "Содержимое поля не соответствует ссылке", field=field)
        elif field in value:
            sha256 = digest(value[field])
        else:
            raise PlannerError("PAYLOAD_CONTENT_MISSING", "Нет объявленного поля или ссылки", field=field)
        result[field] = {"content_sha256": sha256}
    return result
