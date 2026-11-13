"""Связь условий состава с существующим монитором состояния выбранного L3.

Значения здесь не вычисляются: имена и единицы берутся из описания модели,
отсчёты — из её обычного физического исполнения.
"""

import math
from copy import deepcopy

from mission_planner.domain.expressions import validate_expression
from mission_planner.domain.routine_conditions import TIME_NAMES, condition_spec
from mission_planner.errors import PlannerError
from mission_planner.physics.units import metric_converter

OPERATORS = (">=", ">", "<=", "<", "==", "!=")


def native_state_rule(spec, *, selector=None, sandbox=True):
    """Перевести порог или безопасную формулу в прежний ConstraintSpec процедуры."""
    expression = spec["expression"]
    if expression["kind"] == "threshold":
        value = expression["value"]
        try:
            valid = type(value) in (float, int) and math.isfinite(value)
        except OverflowError:
            valid = False
        if expression["operator"] not in OPERATORS or not valid:
            raise PlannerError("SYSTEM_STATE_CONDITION_INVALID", "Нужны сравнение и конечный порог")
        source = f"value {expression['operator']} {value!r}"
        fields, units = {"value": expression["field"]}, {"value": expression["unit"]}
    else:
        source, fields, units = (
            expression["source"],
            deepcopy(expression["state_fields"]),
            deepcopy(expression["units"]),
        )
    if not fields:
        raise PlannerError(
            "SYSTEM_STATE_CONDITION_INVALID", "Условие состояния должно читать хотя бы одно поле модели"
        )
    validate_expression(source)
    rule = {
        "name": "state/" + spec["name"],
        "kind": "hard",
        "approval_state": spec.get("approval_state", "draft"),
        "units": units,
        "expression": {
            "kind": "formula",
            "source": source,
            "state_source": spec["state_source"],
            "state_fields": fields,
            "state_selector": deepcopy(selector or {}),
        },
    }
    _, _, checked_fields, names = condition_spec(rule, sandbox=sandbox)
    if not set(checked_fields) & set(names):
        raise PlannerError("SYSTEM_STATE_CONDITION_INVALID", "Формула должна использовать поле состояния")
    return rule


def validate_state_conditions(system):
    """Проверить ссылки и грамматику без чтения состояния или вызова моделей."""
    ids = {row["id"] for row in [*system["observations"], *system["transfers"]]}
    components = {row["id"] for row in system["components"]}
    names = {row["name"] for row in system.get("constraints", [])}
    for spec in system.get("state_conditions", []):
        if spec["name"] in names:
            raise PlannerError("SYSTEM_STATE_CONDITION_INVALID", "Имена условий программы должны различаться")
        names.add(spec["name"])
        if spec["component_id"] not in components or any(name not in ids for name in spec["goal_ids"]):
            raise PlannerError("SYSTEM_STATE_CONDITION_INVALID", "Укажите существующий объект и задания")
        native_state_rule(spec)


def _request_components(system, assignments, goal_id):
    parents = {row["instrument_id"]: row["carrier_id"] for row in system["mounts"]}
    parents.update(
        {
            row["component_id"]: row["state_owner_component_id"]
            for row in assignments
            if row.get("state_owner_component_id") is not None
        }
    )
    observation = next((row for row in system["observations"] if row["id"] == goal_id), None)
    if observation is not None:
        involved = set(observation["instrument_ids"])
    else:
        request = next(row for row in system["transfers"] if row["id"] == goal_id)
        connection = next(row for row in system["connections"] if row["id"] == request["connection_id"])
        involved = {connection["transmitter_id"], connection["receiver_id"]}
    pending = list(involved)
    while pending:
        parent = parents.get(pending.pop())
        if parent is not None and parent not in involved:
            involved.add(parent)
            pending.append(parent)
    return involved


def bind_state_conditions(planner, intent, context, mapping):
    """Привязать состояние только к исполняющей модели физического участника."""
    specs = context.system.get("state_conditions", [])
    if not specs:
        return
    twin = planner.registry.resolve("twin", intent.scenario)
    for spec in specs:
        assignments = [
            row
            for row in context.assignments
            if row["component_id"] == spec["component_id"]
            and (row["stateful"] or row.get("state_owner_component_id") is not None)
        ]
        if len(assignments) != 1:
            raise PlannerError("SYSTEM_STATE_OWNER_REQUIRED", "У состояния нужен один исполнитель объекта")
        owner = assignments[0]
        if owner["input_ref"] != context.input_ref:
            continue
        description = context.input_objects[context.input_ref][owner["object_id"]]
        source = description.get("state_sources", {}).get(spec["state_source"])
        if source is None:
            raise PlannerError(
                "SYSTEM_STATE_SOURCE_UNAVAILABLE",
                "Источник состояния не объявлен для объекта",
                component_id=spec["component_id"],
                state_source=spec["state_source"],
            )
        if (
            not twin.spec.capabilities.get("routine_conditions")
            or spec["state_source"] not in twin.spec.capabilities.get("routine_state_sources", [])
            or spec["phase"] == "abort"
            and twin.spec.capabilities.get("routine_abort") != "forecast_cut"
        ):
            raise PlannerError(
                "ENGINE_CAPABILITY_MISSING", "Выбранный L3 не исполняет этот контракт состояния"
            )
        rule = native_state_rule(spec, selector=source.get("selector"), sandbox=intent.scenario.sandbox)
        fields = rule["expression"]["state_fields"]
        for alias, field in fields.items():
            if field not in source["fields"]:
                raise PlannerError(
                    "SYSTEM_STATE_FIELD_UNAVAILABLE", "Поле не объявлено выбранной моделью", field=field
                )
            if alias in rule["units"]:
                metric_converter(source["fields"][field]["unit"], rule["units"][alias], field=field)
        if set(rule["units"]) - set(fields) - TIME_NAMES:
            raise PlannerError(
                "SYSTEM_STATE_CONDITION_INVALID", "Единицы должны относиться к переменным формулы"
            )
        for identity in spec["goal_ids"]:
            if identity not in mapping or len(mapping[identity]) != 1:
                raise PlannerError(
                    "SYSTEM_STATE_PROJECTION", "Нужно атомарное задание, исполняемое выбранной моделью"
                )
            if spec["component_id"] not in _request_components(context.system, context.assignments, identity):
                raise PlannerError(
                    "SYSTEM_STATE_GOAL_MISMATCH", "Объект не участвует в этом задании", goal_id=identity
                )
            goal = intent.goals.get(mapping[identity][0])
            if source.get("resource_id") is not None and source["resource_id"] not in goal.resources:
                raise PlannerError(
                    "SYSTEM_STATE_GOAL_MISMATCH", "Объект состояния не является ресурсом нативного задания"
                )
            field = "routine_preconditions" if spec["phase"] == "precondition" else "routine_abort_conditions"
            rules = goal.parameters.setdefault(field, [])
            if any(row["name"] == rule["name"] for row in rules):
                raise PlannerError(
                    "SYSTEM_STATE_CONFLICT", "Условие повторяет уже заданное правило процедуры"
                )
            rules.append(deepcopy(rule))
            goal.provenance.setdefault("system_state_conditions", []).append(
                {
                    "name": spec["name"],
                    "component_id": spec["component_id"],
                    "phase": spec["phase"],
                    "program_goal_id": identity,
                    "component_title": next(
                        row["title"]
                        for row in context.system["components"]
                        if row["id"] == spec["component_id"]
                    ),
                    "state_source": spec["state_source"],
                    "source_title": source["title"],
                    "rule": rule["name"],
                    "sampling": source["sampling"],
                    "expression": deepcopy(spec["expression"]),
                    "fields": {alias: deepcopy(source["fields"][field]) for alias, field in fields.items()},
                }
            )
