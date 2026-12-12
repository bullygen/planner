"""Операции spacecraft: событийный пересчёт миссии (§30 vision_spacecraft).

Отдельная регистрация делает границу сценария видимой разработчику. L1, L2,
L3 и L4 выбираются из профиля; antennaarray не требует этих операций.
"""

from typing import ClassVar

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
from planner.ports.tasks import ScenarioTask
from planner.plugins.scheduler.spacecraft.spacecraft_events import prepare_target_event, repair_target_event


class AddTargetOfOpportunity(ScenarioTask):
    """Сохранить внеплановую цель и новое расписание. При необходимости сравнить решения Парето."""

    TASK = "add_target_of_opportunity"
    PARAMETERS_SCHEMA = object_schema({'event': {'type': 'object'}, 'window_s': {'type': 'array'},
        'goal_ids': {'type': ['array', 'null']}, 'pareto': {'type': ['object', 'null']}}, required=('event', 'window_s'))
    RESULT_TYPES = (ScheduleCandidate,)
    PUBLICATION_TYPES = (PlanEvaluation, OptimizationResult)

    def run_schedulecandidate(self, obj, attributes):
        """event и window_s обязательны; pareto задаёт явные variables и бюджет L1."""
        obj = self.planner.materialize(obj)
        draft, receipt = prepare_target_event(obj, attributes["event"], window_s=attributes["window_s"],
                                               goal_ids=attributes.get("goal_ids"))
        scheduler = self.engine("scheduler", draft.scenario)
        draft.diagnostics["mission_event"] = receipt
        draft = self.keep(draft)
        result = repair_target_event(draft, receipt, scheduler)
        options = attributes.get("pareto")
        receipt = result.diagnostics["mission_event"]
        receipt["pareto_status"] = "not_requested"
        if options is not None:
            trigger = options.get("trigger", "skipped_or_infeasible")
            if trigger not in ("always", "skipped_or_infeasible"):
                raise PlannerError("MISSION_EVENT_PARETO_INVALID", "trigger: always или skipped_or_infeasible")
            if trigger == "always" or receipt["outcome"] != "scheduled":
                optimized = self._neighborhood(draft, receipt, scheduler, options)
                receipt.update(pareto_status="computed", optimization_ref=optimized.name)
            else:
                receipt["pareto_status"] = "not_needed"
        return self.keep(result)

    def _neighborhood(self, draft, receipt, scheduler, options):
        """Менять только предпочтительные старты выбранных будущих целей.

Никакой scalar score не выбирает победителя из Pareto: отдельный результат
сохраняет объективные метрики всех проверенных альтернатив для пользователя.
"""
        if self.planner.run_directory is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Pareto требует каталог durable run")
        variables = options["variables"]
        for variable in variables:
            goal_id = variable.get("goal_id")
            bounds = variable.get("bounds", [])
            if (variable.get("kind") != "preferred_start" or goal_id not in receipt["goal_ids"]
                    or len(bounds) != 2 or not receipt["window_s"][0] <= bounds[0] < bounds[1]
                    <= receipt["window_s"][1] - draft.goals.get(goal_id).duration_s):
                raise PlannerError("MISSION_EVENT_PARETO_INVALID", "L1 может менять только старты выбранных будущих целей внутри окна")
        intent = ExperimentIntent(name="event-neighborhood", scenario=draft.scenario.clone(), goals=draft.goals.clone(),
                                  blocks=[b.clone() for b in draft.blocks],
                                  decisions=dict(draft.repaired_decisions, event_parent_schedule_hash=schedule_hash(draft),
                                                 event_hash=receipt["event_hash"]), seed=draft.scenario.seed)

        varied_goals = {variable['goal_id'] for variable in variables}

        def repair(candidate):
            local = draft.clone()
            # Reopen only the future observations whose timing the scientist chose to vary.
            local.actions = [a for a in local.actions if a.goal_id not in varied_goals or a.locked or a.block_id]
            local.repaired_decisions = candidate.decisions
            local.scenario = candidate.scenario
            return self.keep(repair_target_event(local, receipt, scheduler))

        return optimize_repaired_plans(self, intent, options, repair, directory="event-neighborhood")


class PlanSurvey(ScenarioTask):
    """Spacecraft: добавить цельный спектральный обзор с проверкой native переходов."""

    TASK = "plan_survey"
    # Accept archived calls while offering only the active controls to the form.
    _archived = {'patternProperties': {'^initial_starts_s$': {'type': ['array', 'null'], 'deprecated': True}}}
    PARAMETERS_SCHEMA = object_schema({'restarts': {'type': 'integer'}}, error_code='1338_SURVEY_CONFIG_INVALID') | _archived
    PARAMETER_VARIANTS: ClassVar = {'ScheduleCandidate': object_schema({'survey_name': {'type': 'string'},
        'restarts': {'type': 'integer'}}, required=('survey_name',), error_code='1338_SURVEY_CONFIG_INVALID') | _archived}
    RESULT_TYPES = (ScheduleCandidate,)

    def run_experimentintent(self, obj, attributes):
        """Отдельный обзор без существующих действий миссии."""
        obj = self.planner.materialize(obj)
        mission = ScheduleCandidate(name="survey-mission", scenario=obj.scenario.clone(), goals=Goals(name="mission-goals"))
        return self._plan(mission, obj, attributes)

    def run_schedulecandidate(self, obj, attributes):
        """Добавить ранее сохранённый обзор к существующей миссии."""
        if not isinstance(attributes.get("survey_name"), str):
            raise PlannerError("SURVEY_CONFIG_INVALID", "Укажите survey_name и параметры рестартов")
        survey = self.planner.materialize(self.planner.project.get_item(attributes["survey_name"]))
        return self._plan(self.planner.materialize(obj), survey, {k: v for k, v in attributes.items() if k != "survey_name"})

    def _plan(self, mission, survey, attributes):
        from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
        if set(attributes) - {"restarts", "initial_starts_s"}:
            raise PlannerError("SURVEY_CONFIG_INVALID", "Неизвестный параметр поиска обзора")
        if not isinstance(survey, ExperimentIntent) or survey.scenario.scenario != "spacecraft":
            raise PlannerError("SURVEY_CONFIG_INVALID", "Нужен ExperimentIntent обзора spacecraft")
        if survey.scenario.profile.scheduler != "gds":
            raise PlannerError("SURVEY_ENGINE_UNSUPPORTED", "Поиск обзора требует профиля scheduler=gds")
        result = plan_spectral_survey(mission, survey,
            restarts=attributes.get("restarts", 3),
            spacecraft_twin=self.engine("twin", survey.scenario),
            control=self.planner.control, progress=self.planner.progress)
        return self.keep(result)


class SaveSurveyBlock(ScenarioTask):
    """Spacecraft: сохранить проверенный обзор вместе с управляющими действиями."""

    TASK = "save_survey_block"
    PARAMETERS_SCHEMA = object_schema({'survey_id': {'type': 'string'}, 'start_s': {'type': 'number'},
        'end_s': {'type': 'number'}}, required=('survey_id', 'start_s', 'end_s'), error_code='1338_SURVEY_CONFIG_INVALID')
    RESULT_TYPES = (PlanNode,)

    def run_schedulecandidate(self, obj, attributes):
        """survey_id и окно заданы в intent; сохранённый блок доступен для insert/move."""
        from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_block
        if set(attributes) != {"survey_id", "start_s", "end_s"}:
            raise PlannerError("SURVEY_CONFIG_INVALID", "Укажите survey_id, start_s и end_s")
        return self.keep(spectral_survey_block(self.planner.materialize(obj), **attributes))


TASKS = (AddTargetOfOpportunity, PlanSurvey, SaveSurveyBlock)
