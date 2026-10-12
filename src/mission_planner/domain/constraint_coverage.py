"""Общий отчёт §9.2 PDF для всех сценариев, без запуска вычислительных движков.

Библиотечное правило не становится активным от самого факта сохранения.
Применяемые правила берутся из выбранного snapshot, процедур целей и блоков.
Свидетельство проверки относится к конкретному снимку и содержимому плана;
оно не является доказательством достаточности инженерной модели вообще.
"""

from mission_planner.domain.models import (
    ConstraintCoverageReport, ConstraintSpec, ExperimentIntent, PlanEvaluation,
    RoutineDefinition, ScenarioSnapshot, ScheduleCandidate, TwinRunResult,
)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


CATEGORIES = ("without_owner", "without_evidence", "unreleased", "incomplete_routines",
              "unformalized_violations", "revalidation_required", "inactive_constraints",
              "validation_evidence", "unavailable_payloads", "invalid_evidence")


def _context(entity):
    """Выбрать физический контекст по типу, не угадывая его по имени объекта."""
    if isinstance(entity, ScenarioSnapshot):
        return entity, None
    if isinstance(entity, ExperimentIntent):
        return entity.scenario, entity
    if isinstance(entity, ScheduleCandidate):
        return entity.scenario, entity
    if isinstance(entity, TwinRunResult):
        return entity.schedule.scenario, entity.schedule
    if isinstance(entity, PlanEvaluation):
        return entity.schedule.scenario, entity.schedule
    raise PlannerError("COVERAGE_CONTEXT_INVALID", "Выберите сценарий, научную задачу, расписание или результат исполнения")


def _rules(scenario, plan, *, executed_only=False):
    """Правила снимка, процедур и вложенных блоков; область входит в свидетельство."""
    for index, rule in enumerate(scenario.config.get("constraints", [])):
        yield f"config.constraints[{index}]", rule.to_dict() if isinstance(rule, ConstraintSpec) else rule
    executed = {action.goal_id for action in getattr(plan, "actions", ())} if executed_only else None
    for goal in plan.goals.get_items() if plan is not None else ():
        if executed is not None and goal.name not in executed:
            continue
        for field in ("routine_preconditions", "routine_abort_conditions"):
            for index, rule in enumerate(goal.parameters.get(field, [])):
                yield (f"goals[{goal.name}].parameters.{field}[{index}]",
                       rule.to_dict() if isinstance(rule, ConstraintSpec) else rule)
    def nodes(node, path):
        for index, rule in enumerate(node.constraints):
            yield f"{path}.constraints[{index}]", rule.to_dict()
        for index, child in enumerate(node.children):
            yield from nodes(child, f"{path}.children[{index}]")
    for index, placement in enumerate(getattr(plan, "blocks", ())):
        yield from nodes(placement.node, f"blocks[{index}].node")


def coverage_report(project, *, object_name=None, offset=0, page_size=100):
    """Считать категории поточно, сохраняя только страницу каждой из них.

Отсутствие старого подтверждения означает необходимость проверки. Никакие
provenance-поля пользовательского ConstraintSpec не объявляют его проверенным.
Вынесенные массивы не подгружаются: неполнота свидетельств видна отдельно.
"""
    if (type(offset) is not int or offset < 0 or type(page_size) is not int
            or not 1 <= page_size <= 200):
        raise PlannerError("COVERAGE_PAGE_INVALID", "Нужны offset ≥ 0 и page_size от 1 до 200")
    counts, items = dict.fromkeys(CATEGORIES, 0), {key: [] for key in CATEGORIES}
    def emit(category, row):
        position = counts[category]
        counts[category] += 1
        if offset <= position < offset + page_size:
            items[category].append(row)

    scenario = plan = None
    current_hash = None
    active = []
    if object_name is not None:
        scenario, plan = _context(project.get_item(object_name))
        current_hash = digest(scenario.to_dict())
        active = list(_rules(scenario, plan))
        for value, prefix in ((scenario, "scenario"), (plan, "plan")):
            if value is not None:
                fields = sorted(set(value.payload_refs) & {"config", "blocks", "goals"})
                if fields:
                    emit("unavailable_payloads", {"name": object_name,
                         "fields": [prefix + "." + field for field in fields]})
        for goal in plan.goals.get_items() if plan is not None else ():
            if "parameters" in goal.payload_refs:
                emit("unavailable_payloads", {"name": object_name,
                    "fields": [f"goals[{goal.name}].parameters"]})
    active_hashes = {digest(rule) for _, rule in active}
    covered_codes = {code for _, rule in active if rule.get("kind") in ("hard", "simulator_dependent")
                     for code in rule.get("violation_codes", []) if isinstance(code, str)}
    known_rule_names = {rule.get("name") for _, rule in active}
    members = project.get_items()
    known_rule_names.update(item.name for item in members if isinstance(item, ConstraintSpec))

    def inspect_rule(rule, reference, active_rule):
        row = {"name": rule.get("name", reference), "reference": reference, "active": active_rule}
        for category, present in (("without_owner", rule.get("owner")),
                                  ("without_evidence", rule.get("evidence_refs"))):
            if not present:
                emit(category, row)
        if rule.get("approval_state") != "released":
            emit("unreleased", row)
        if not active_rule:
            emit("inactive_constraints", row)

    for path, rule in active:
        inspect_rule(rule, f"{object_name}:{path}", True)
    for member in members:
        if isinstance(member, ConstraintSpec) and digest(member.to_dict()) not in active_hashes:
            inspect_rule(member.to_dict(), member.name, False)
        if isinstance(member, RoutineDefinition):
            missing = []
            if not member.preconditions:
                missing.append("preconditions")
            if not member.effects:
                missing.append("effects")
            unresolved = [ref for ref in member.preconditions if ref not in known_rule_names]
            if missing or unresolved:
                emit("incomplete_routines", {"name": member.name, "missing": missing,
                                              "unresolved_preconditions": unresolved})

    validated = set()
    selected_identity = schedule_hash(plan) if isinstance(plan, ScheduleCandidate) else None
    for member in members:
        execution = None
        if isinstance(member, TwinRunResult):
            execution = member
        elif isinstance(member, PlanEvaluation):
            execution = member.twin
        candidate = (member if isinstance(member, ScheduleCandidate) else
                     member.schedule if isinstance(member, (TwinRunResult, PlanEvaluation)) else None)
        if candidate is None or scenario is None:
            continue
        # Полный trace для идентичности плана не нужен; вынесенные inputs нужны.
        missing = set(candidate.payload_refs) - {"state_trace"}
        missing.update("scenario." + field for field in candidate.scenario.payload_refs)
        missing.update(f"goals[{goal.name}].parameters" for goal in candidate.goals.get_items()
                       if "parameters" in goal.payload_refs)
        if execution is not None:
            missing.update("execution." + field for field in execution.payload_refs if field not in {"telemetry", "executed_actions", "final_state"})
            missing.update("feedback." + field for field in execution.feedback.payload_refs if field != "resource_profiles")
        if missing:
            emit("unavailable_payloads", {"name": member.name, "fields": sorted(missing)})
            continue
        if digest(candidate.scenario.to_dict()) != current_hash:
            continue
        identity = schedule_hash(candidate)
        if execution is not None and schedule_hash(execution.schedule) != identity:
            emit("invalid_evidence", {"name": member.name, "reason": "execution_schedule_mismatch"})
            continue
        checked = candidate.status == "FEASIBLE" and candidate.checked_hash == identity
        dynamic = candidate.diagnostics.get("check_level") == "dynamics"
        confirmed = (checked and not candidate.violations and
                     (dynamic if execution is None else execution.success and not execution.feedback.violations))
        if selected_identity is not None and identity != selected_identity:
            confirmed = False
        if confirmed:
            validated.update((path, digest(rule)) for path, rule in _rules(candidate.scenario, candidate, executed_only=True))
            emit("validation_evidence", {"name": member.name, "schedule_hash": identity,
                                          "scenario_hash": current_hash})
        violations = execution.feedback.violations if execution is not None else candidate.violations
        if execution is None and not dynamic:
            continue
        for violation in violations:
            if violation.code in covered_codes:
                continue
            emit("unformalized_violations", {"name": member.name, "code": violation.code,
                "message": violation.message, "activity_ids": list(violation.activity_ids),
                "time_range": list(violation.time_range), "source": "L3" if execution is not None else "checker"})
    for path, rule in active:
        if (path, digest(rule)) not in validated:
            emit("revalidation_required", {"name": rule.get("name", path),
                 "reference": f"{object_name}:{path}", "scenario_hash": current_hash,
                 "reason": "no_matching_dynamic_validation"})
    return ConstraintCoverageReport(name="constraint-coverage", context_ref=object_name,
        scenario_hash=current_hash, counts=counts, items=items, offset=offset, page_size=page_size)
