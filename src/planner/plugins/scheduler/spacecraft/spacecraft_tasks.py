"""Операции spacecraft: событийный пересчёт миссии (§30 vision_spacecraft).

Отдельная регистрация делает границу варианта видимой разработчику. L1, L2,
L3 и L4 выбираются из профиля; antennaarray не требует этих операций.
"""

from planner.domain import (
    ExperimentIntent,
    Goals,
    OptimizationResult,
    PlanEvaluation,
    PlanNode,
    ScheduleCandidate,
)
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.operations.workflow import optimize_repaired_plans
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.plugins.scheduler.window import event_search
from planner.runtime.engines.scheduling import selected_scheduler
from planner.plugins.scheduler.spacecraft.dynamics.events import prepare_target_event, repair_target_event


@project_task("add_target_of_opportunity", (ScheduleCandidate,), (ScheduleCandidate,),
    publication_types=(PlanEvaluation, OptimizationResult),
    parameters_schema=object_schema({'event': {'type': 'object'}, 'window_s': {'type': 'array'},
        'goal_ids': {'type': ['array', 'null']}, 'pareto': {'type': ['object', 'null']}}, required=('event', 'window_s')))
def AddTargetOfOpportunity(context, obj, attributes):
    """Добавить внеплановую цель и при необходимости сравнить допустимые старты будущих наблюдений."""
    draft, receipt = prepare_target_event(context.planner.materialize(obj), attributes["event"],
                                         window_s=attributes["window_s"], goal_ids=attributes.get("goal_ids"))
    scheduler = selected_scheduler(context.planner.registry, draft.snapshot)
    draft.diagnostics["mission_event"] = receipt
    draft = context.keep(draft)
    result = repair_target_event(draft, receipt, scheduler)
    receipt = result.diagnostics["mission_event"]
    options = attributes.get("pareto")
    intent = event_search(context, draft, receipt, options, name="event-neighborhood",
        trigger="skipped_or_infeasible", needed=receipt["outcome"] != "scheduled",
        error_code="0680_MISSION_EVENT_PARETO_INVALID", kinds=("preferred_start",))
    if intent is not None:
        intent.decisions.update(event_parent_schedule_hash=schedule_hash(draft), event_hash=receipt["event_hash"])
        varied_goals = {variable["goal_id"] for variable in options["variables"]}

        def repair(candidate):
            local = draft.clone()
            local.actions = [a for a in local.actions if a.goal_id not in varied_goals or a.locked or a.block_id]
            local.repaired_decisions = candidate.decisions
            local.set({'snapshot': candidate.snapshot})
            return context.keep(repair_target_event(local, receipt, scheduler))

        optimized = optimize_repaired_plans(context, intent, options, repair, directory="event-neighborhood")
        receipt.update(pareto_status="computed", optimization_ref=optimized.name)
    return context.keep(result)


@project_task("plan_survey", (ExperimentIntent, ScheduleCandidate), (ScheduleCandidate,),
    parameters_schema=object_schema({'restarts': {'type': 'integer'}}, error_code='1338_SURVEY_CONFIG_INVALID'),
    parameter_variants={'ScheduleCandidate': object_schema({'survey_name': {'type': 'string'},
        'restarts': {'type': 'integer'}}, required=('survey_name',), error_code='1338_SURVEY_CONFIG_INVALID')})
def PlanSurvey(context, obj, attributes):
    """Spacecraft: добавить цельный спектральный обзор с проверкой native переходов."""
    # Отдельный обзор или добавление выбранного обзора к существующей миссии.
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
    if isinstance(obj, ScheduleCandidate):
        survey = context.planner.materialize(context.planner.project.get_item(attributes["survey_name"]))
        mission = context.planner.materialize(obj)
    else:
        survey = context.planner.materialize(obj)
        mission = ScheduleCandidate(name="survey-mission", snapshot=survey.snapshot.clone(), goals=Goals(name="mission-goals"))
    if not isinstance(survey, ExperimentIntent) or survey.snapshot.domain != "spacecraft":
        raise PlannerError("SURVEY_CONFIG_INVALID", "Нужен ExperimentIntent обзора spacecraft")
    if survey.snapshot.profile.scheduler != "gds":
        raise PlannerError("SURVEY_ENGINE_UNSUPPORTED", "Поиск обзора требует профиля scheduler=gds")
    result = plan_spectral_survey(mission, survey,
        restarts=attributes.get("restarts", 3),
        twin=context.planner.registry.resolve("twin", survey.snapshot),
        control=context.planner.control, progress=context.planner.progress)
    return context.keep(result)


@project_task("save_survey_block", (ScheduleCandidate,), (PlanNode,),
    parameters_schema=object_schema({'survey_id': {'type': 'string'}, 'start_s': {'type': 'number'},
        'end_s': {'type': 'number'}}, required=('survey_id', 'start_s', 'end_s'), error_code='1338_SURVEY_CONFIG_INVALID'))
def SaveSurveyBlock(context, obj, attributes):
    """Spacecraft: сохранить проверенный обзор вместе с управляющими действиями."""
    # survey_id и окно заданы в intent; сохранённый блок доступен для insert/move.
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_block
    return context.keep(spectral_survey_block(context.planner.materialize(obj), **attributes))


TASKS = (AddTargetOfOpportunity, PlanSurvey, SaveSurveyBlock)
