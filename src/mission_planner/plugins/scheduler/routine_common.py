"""Общая компиляция явных параметров; здесь нет модели антенны или ресурсов КА."""

from copy import deepcopy
import math

from mission_planner.domain import ObservationGoal
from mission_planner.domain import ConstraintSpec
from mission_planner.domain.routine_conditions import condition_spec
from mission_planner.errors import PlannerError


def require_condition_capability(goal, twin):
    """Обработчик не передаёт условия исполнителю, который их молча проигнорирует."""
    runtime = goal.parameters.get("routine_abort_conditions") or any(
        rule["expression"].get("state_fields") for rule in goal.parameters.get("routine_preconditions", []))
    if runtime and not twin.spec.capabilities.get("routine_conditions"):
        raise PlannerError("ENGINE_CAPABILITY_MISSING", "Выбранный twin не поддерживает условия процедур")


def recompile_bound_goal(compiler, definition, goal, scenario, *, engines):
    """Проверить физический контракт прежней цели тем же компилятором.

    Условия берутся из сохранённых ConstraintSpec, а не из нового окружения.
    Реестр отдельно требует побайтно равные значимые поля результата.
    """
    physical = deepcopy(goal.parameters)
    constraints = {}
    for field in ('routine_preconditions', 'routine_abort_conditions'):
        for rule in physical.pop(field, []):
            item = ConstraintSpec.from_dict(rule)
            if item.name in constraints and constraints[item.name].to_dict() != item.to_dict():
                raise PlannerError('ROUTINE_CONDITION_INVALID', 'Разные определения одноимённого условия')
            constraints[item.name] = item
    return compiler.compile(definition, {'duration_s': goal.duration_s,
        'resources': list(goal.resources), 'action_parameters': physical}, scenario, engines=engines,
        name=goal.name, target_id=goal.target_id, windows=[w.clone() for w in goal.windows],
        priority=goal.priority, optional=goal.optional, constraints=constraints)


def build_goal(definition, parameters, scenario, *, name, target_id, windows, priority, optional,
               constraints, model_refs, state_sources=(), state_validators=None):
    """Длительность задаётся в SI-секундах; динамику эффектов выполняет L3."""
    for field, expected in model_refs.items():
        if getattr(definition, field) != expected:
            raise PlannerError("ROUTINE_MODEL_UNSUPPORTED", "Неизвестная модель процедуры", field=field, expected=expected)
    if set(parameters) - {"duration_s", "action_parameters", "resources"} or set(definition.effects) - {"action_parameters", "resources"}:
        raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Обработчик принимает duration_s, action_parameters и resources; effects — последние два поля")
    duration = parameters.get("duration_s")
    if type(duration) not in (float, int) or not math.isfinite(duration) or duration <= 0:
        raise PlannerError("ROUTINE_DURATION_INVALID", "duration_s должна быть конечной положительной длительностью в SI-секундах")
    defaults = definition.effects.get("action_parameters", {})
    supplied = parameters.get("action_parameters", {})
    resources = parameters.get("resources", definition.effects.get("resources"))
    if (not isinstance(defaults, dict) or not isinstance(supplied, dict) or not isinstance(resources, list)
            or not resources or any(not isinstance(x, str) or not x for x in resources) or len(set(resources)) != len(resources)):
        raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Нужны словарь параметров и непустой список различных ресурсов")
    physical = {**deepcopy(defaults), **deepcopy(supplied)}
    for field, references in (("routine_preconditions", definition.preconditions), ("routine_abort_conditions", definition.abort_conditions)):
        if field in physical:
            raise PlannerError("ROUTINE_PARAMETERS_INVALID", "Условия формируются из ссылок определения", field=field)
        rules = []
        for ref in references:
            rule = constraints[ref].to_dict()
            _, expression, _, _ = condition_spec(rule, sandbox=scenario.sandbox)
            source = expression.get("state_source", "clock")
            if source not in ("clock", *state_sources):
                raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "Источник состояния не поддерживается этим обработчиком", state_source=source)
            validator = (state_validators or {}).get(source)
            if validator is not None:
                validator(expression.get("state_selector", {}), resources)
            elif expression.get("state_selector"):
                raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "Источник не поддерживает селектор состояния", state_source=source)
            rules.append(rule)
        physical[field] = rules
    return ObservationGoal(name=name, kind=definition.kind, target_id=target_id, duration_s=float(duration),
                           resources=resources, parameters=physical, windows=windows, priority=priority, optional=optional)
