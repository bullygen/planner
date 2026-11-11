"""Дополнительные сохранённые входы вычислителя через обычную операцию MSB."""

from mission_planner.domain.models import Entity
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


def schedule_inputs(schedule, requested):
    """После проверки ссылки берутся из её свидетельства, если не указаны явно."""
    if requested is not None:
        return requested
    saved = schedule.diagnostics.get("runtime_inputs", {})
    try:
        return {key: record["object_name"] for key, record in saved.items()}
    except (TypeError, AttributeError, KeyError) as error:
        raise PlannerError("RUNTIME_INPUTS_INVALID", "Повреждены ссылки на входы проверки") from error


def resolve_inputs(planner, references):
    """Имена входов модели → независимые копии объектов текущего проекта."""
    if references is None:
        return {}
    if not isinstance(references, dict) or any(
        not isinstance(key, str) or not key.strip() or not isinstance(name, str) or not name.strip()
        for key, name in references.items()
    ):
        raise PlannerError(
            "RUNTIME_INPUTS_INVALID", "Нужен словарь имён входов и сохранённых объектов проекта"
        )
    result = {}
    for key, name in references.items():
        try:
            value = planner.project.get_item(name)
        except (KeyError, ValueError) as error:
            raise PlannerError(
                "RUNTIME_INPUT_MISSING", "Объект дополнительного входа отсутствует", input=key
            ) from error
        if not isinstance(value, Entity):
            raise PlannerError(
                "RUNTIME_INPUTS_INVALID", "Вход должен быть сохраняемым объектом данных", input=key
            )
        result[key] = planner.materialize(value).clone()
    return result


def bind_inputs(engine, inputs):
    """Связать копию выбранного движка; реестр и входные объекты не изменяются."""
    if not inputs:
        return engine, {}
    method = getattr(engine, "with_inputs", None)
    if not callable(method) or not engine.spec.capabilities.get("runtime_inputs"):
        raise PlannerError("RUNTIME_INPUTS_UNSUPPORTED", "Выбранная модель не объявляет дополнительные входы")
    identities = {key: digest(value.to_dict()) for key, value in inputs.items()}
    bound = method(inputs)
    if bound is engine or any(
        getattr(bound.spec, key) != getattr(engine.spec, key)
        for key in ("plugin_id", "kind", "implementation_digest")
    ):
        raise PlannerError("RUNTIME_INPUTS_INVALID", "Нужна отдельная привязка той же модели")
    check_inputs(inputs, identities)
    return bound, identities


def check_inputs(inputs, identities):
    """Проверить сохранность предоставленных данных после подключения и расчёта."""
    if set(inputs) != set(identities) or any(
        digest(value.to_dict()) != identities[key] for key, value in inputs.items()
    ):
        raise PlannerError("RUNTIME_INPUT_CHANGED", "Вычислитель изменил дополнительный вход")


def input_provenance(inputs, identities):
    return {
        key: {"object_name": value.name, "type": type(value).__name__, "content_hash": identities[key]}
        for key, value in inputs.items()
    }
