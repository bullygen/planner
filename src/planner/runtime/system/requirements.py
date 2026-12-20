"""Выбор наблюдений и стандартные условия L2 из единственной общей программы.

Формулы здесь только привязываются к ID целей. Их грамматика, секунды времени
и проверка принадлежат domain.formula_constraints; физика не вычисляется.
"""

from copy import deepcopy

from planner.domain.rules.expressions import expression_variables
from planner.domain.formula_constraints import bind_formula
from planner.domain.rules.observation_conditions import predicate_groups
from planner.domain.precedence import validate_precedence
from planner.domain.preferences import bind_preference
from planner.errors import PlannerError

OBSERVATION_PARAMETERS = ('scientific_value', 'urgency', 'partial_science_allowed')


def observation_parameters(request):
    """Явные требования наблюдения; отсутствие не заменяется нулём или False."""
    return {key: request[key] for key in OBSERVATION_PARAMETERS if key in request}


def optional_observations(system):
    """Обязательная доставка требует получения всех указанных в ней наблюдений."""
    optional = {row["id"] for row in system["observations"] if row.get("optional")}
    if optional:
        for transfer in system["transfers"]:
            optional.difference_update(transfer["observation_ids"])
    return optional


def validate_requirements(system):
    """Проверить имена, области формул и ссылки наблюдений до выбора моделей."""
    ids = {row["id"]: row["id"] for row in [*system["observations"], *system["transfers"]]}
    rules = {}
    for rule in system.get("constraints", []):
        name = rule["name"]
        if name in rules:
            raise PlannerError(
                "SYSTEM_CONSTRAINT_DUPLICATE", "Имена условий должны быть разными", constraint=name
            )
        rules[name] = bind_requirement(rule, ids, sandbox=True)
    for observation in system["observations"]:
        groups = predicate_groups(observation.get("predicates", {}))
        for names in groups.values():
            for name in names:
                if name not in rules or observation["id"] not in rules[name]:
                    raise PlannerError(
                        "SYSTEM_PREDICATE_SCOPE",
                        "Условие должно существовать и относиться к этому наблюдению",
                        observation_id=observation["id"],
                        constraint=name,
                    )


def bind_requirement(rule, ids, *, sandbox):
    """Проверить обычный ConstraintSpec и вернуть его область общих/нативных ID."""
    expression = rule.get("expression", {})
    kind = expression.get("kind")
    if rule.get("kind") == "soft":
        scope = bind_preference(rule, ids, reference=rule["name"], sandbox=sandbox).goal_ids
    elif rule.get("kind") == "hard" and kind == "formula":
        scope = bind_formula(rule, ids, reference=rule["name"], sandbox=sandbox).goal_ids
    elif rule.get("kind") == "hard" and kind == "precedence":
        validate_precedence(rule, ids, sandbox=sandbox)
        scope = (ids[expression["before"]], ids[expression["after"]])
    else:
        raise PlannerError(
            "SYSTEM_CONSTRAINT_UNSUPPORTED",
            "Поддержаны обязательные формулы/предшествование и мягкие формулы/пригодность/предшествование",
        )
    if kind in ("formula", "suitability"):
        unsupported = expression_variables(expression["source"]) - {"start", "duration"}
        if unsupported:
            raise PlannerError(
                "SYSTEM_CONSTRAINT_CONTEXT",
                "Общая временная формула использует только start и duration",
                constraint=rule["name"],
                variables=sorted(unsupported),
            )
    return tuple(scope)


def project_requirements(system, present):
    """Оставить применимые формулы одного исполнителя после проверки всей программы."""
    result = []
    all_ids = [row["id"] for row in [*system["observations"], *system["transfers"]]]
    for raw in system.get("constraints", []):
        if raw["expression"]["kind"] == "precedence":
            # Связь двух разных исполнителей остаётся у общего L2. Локальный
            # план не может утверждать время или наличие чужого действия.
            if {raw["expression"]["before"], raw["expression"]["after"]} <= present:
                result.append(deepcopy(raw))
            continue
        ids = [name for name in raw["expression"].get("goal_ids", all_ids) if name in present]
        if ids:
            rule = deepcopy(raw)
            rule["expression"]["goal_ids"] = ids
            result.append(rule)
    return result


def native_requirements(system, mapping, *, sandbox):
    """Перевести общие ID в атомарные нативные цели, сохранив обычный ConstraintSpec."""
    if not system.get("constraints"):
        return []
    native = {name: name for names in mapping.values() for name in names}
    result = []
    for raw in system["constraints"]:
        rule = deepcopy(raw)
        pair = rule["expression"]["kind"] == "precedence"
        ids = (
            [rule["expression"][key] for key in ("before", "after")]
            if pair
            else rule["expression"].get("goal_ids", mapping)
        )
        if any(name not in mapping or len(mapping[name]) != 1 for name in ids):
            raise PlannerError(
                "SYSTEM_CONSTRAINT_PROJECTION",
                "Условию нужно однозначное соответствие общих и нативных целей",
            )
        if pair:
            rule["expression"].update(before=mapping[ids[0]][0], after=mapping[ids[1]][0])
        else:
            rule["expression"]["goal_ids"] = [mapping[name][0] for name in ids]
        bind_requirement(rule, native, sandbox=sandbox)
        result.append(rule)
    return result


def apply_requirements(intent, system, mapping):
    """Дополнить новую программу, не меняя закреплённый физический вход."""
    local_rules = {rule["name"] for rule in system.get("constraints", [])}
    optional = optional_observations(system)
    for request in system["observations"]:
        names = mapping[request["id"]]
        parameters = observation_parameters(request)
        if parameters and len(names) != 1:
            raise PlannerError(
                'SYSTEM_OBSERVATION_REQUIREMENT_PROJECTION',
                'Индивидуальные веса и допуск частичной экспозиции требуют одной нативной цели',
                observation_id=request['id'],
            )
        if request["id"] in optional and len(names) != 1:
            raise PlannerError(
                "SYSTEM_OPTIONAL_PROJECTION", "Пропуск составного наблюдения требует атомарной группы целей"
            )
        for name in names:
            goal = intent.goals.get(name)
            # Требование применяет предметный компилятор. Слепое добавление
            # параметра здесь позволило бы модели молча его игнорировать.
            for key, value in parameters.items():
                actual = goal.parameters.get(key)
                if (key not in goal.parameters or actual != value
                        or isinstance(actual, bool) != isinstance(value, bool)):
                    raise PlannerError(
                        'SYSTEM_OBSERVATION_REQUIREMENT_UNSUPPORTED',
                        'Компилятор модели не применил индивидуальное требование наблюдения',
                        observation_id=request['id'], goal_id=name, field=key,
                    )
            if "priority" in request:
                goal.priority = float(request["priority"])
            goal.optional = request["id"] in optional
            if "predicates" in request:
                goal.parameters["predicates"] = {
                    key: [name for name in names if name in local_rules]
                    for key, names in predicate_groups(request["predicates"]).items()
                }
    rules = native_requirements(system, mapping, sandbox=intent.snapshot.sandbox)
    if rules:
        existing = intent.snapshot.config.get("constraints", [])
        if {rule["name"] for rule in existing} & local_rules:
            raise PlannerError(
                "SYSTEM_CONSTRAINT_CONFLICT",
                "Имена условий общей программы и модели должны различаться",
            )
        intent.snapshot.config["constraints"] = [*existing, *rules]
