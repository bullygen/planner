"""Каноническая идентичность данных с явно объявленными выносимыми полями."""

from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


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
    """Локальные имена полей; декларация — данные, а не Python путь или сценарий."""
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
