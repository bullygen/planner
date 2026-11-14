"""Операции spacecraft: событийный пересчёт миссии (§30 vision_spacecraft).

Отдельная регистрация делает границу сценария видимой разработчику. L1, L2,
L3 и L4 выбираются из профиля; antennaarray не требует этих операций.
"""

from mission_planner.domain import Action, ExperimentIntent, Goals, OptimizationResult, PlanEvaluation, ScheduleCandidate, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.operations.workflow import objective_values
from mission_planner.domain.objectives import objective_units
from mission_planner.scenarios.spacecraft.spacecraft_events import prepare_target_event
from mission_planner.scenarios.spacecraft.spacecraft_events import repair_target_event


class AddTargetOfOpportunity(ScenarioTask):
    """Сохранить событие и новую версию плана, при необходимости исследовать Pareto."""

    TASK = "add_target_of_opportunity"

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
        from mission_planner.operations.workflow import configured_science
        observation, scientific = configured_science(self.planner.registry, intent.scenario)

        def evaluate(candidate):
            local = draft.clone()
            local.repaired_decisions = candidate.decisions
            for action in local.actions:
                if action.goal_id in receipt["goal_ids"]:
                    action.start_s = candidate.decisions.get("preferred_starts_s", {}).get(action.goal_id, action.start_s)
            placed = {a.goal_id for a in local.actions}
            for goal_id, start_s in candidate.decisions.get("preferred_starts_s", {}).items():
                if goal_id in receipt["goal_ids"] and goal_id not in placed:
                    goal = local.goals.get(goal_id)
                    local.actions.append(Action(name=goal.name, goal_id=goal.name, kind=goal.kind,
                        target_id=goal.target_id, start_s=start_s, duration_s=goal.duration_s,
                        resources=goal.resources, parameters=goal.parameters))
            checked = self.keep(repair_target_event(local, receipt, scheduler))
            if checked.status != "FEASIBLE":
                return self.keep(PlanEvaluation(name="event-infeasible", schedule=checked, feasible=False))
            execution = self.planner.simulate(checked, seed=candidate.seed)
            if not execution.success:
                return self.keep(PlanEvaluation(name="event-infeasible", schedule=checked, feasible=False, twin=execution))
            science = (self.planner.infer(self.planner.synthesize(execution, seed=candidate.seed))
                       if scientific is not None else None)
            robustness = {}
            if candidate.scenario.config.get("robustness"):
                robustness = self.planner.assess(checked, **candidate.scenario.config["robustness"]).summary
            values = objective_values(checked, science, self.planner.materialize(execution), robustness,
                                      observation=observation)
            return self.keep(PlanEvaluation(name="event-evaluation", schedule=checked, feasible=True,
                                            twin=execution, science=science, robustness=robustness, objectives=values,
                                            objective_units=objective_units(checked.scenario)))

        result = self.engine("outer", draft.scenario).optimize(intent, variables, evaluate,
            self.planner.run_directory / "event-neighborhood", mode="pareto",
            generations=options.get("generations", 10), population=options.get("population", 24),
            control=self.planner.control, progress=self.planner.progress)
        return self.keep(OptimizationResult(name="event-pareto", mode="pareto", results=result))


class PlanSurvey(ScenarioTask):
    """Spacecraft: добавить цельный спектральный обзор с проверкой native переходов."""

    TASK = "plan_survey"

    def run_experimentintent(self, obj, attributes):
        """Отдельный обзор без существующих действий миссии."""
        obj = self.planner.materialize(obj)
        mission = ScheduleCandidate(name="survey-mission", scenario=obj.scenario.clone(), goals=Goals(name="mission-goals"))
        return self._plan(mission, obj, attributes)

    def run_schedulecandidate(self, obj, attributes):
        """survey_name — сохранённый ExperimentIntent, initial_starts_s — приближения рестартов."""
        if not isinstance(attributes.get("survey_name"), str):
            raise PlannerError("SURVEY_CONFIG_INVALID", "Укажите survey_name и параметры рестартов")
        survey = self.planner.materialize(self.planner.project.get_item(attributes["survey_name"]))
        return self._plan(self.planner.materialize(obj), survey, {k: v for k, v in attributes.items() if k != "survey_name"})

    def _plan(self, mission, survey, attributes):
        from mission_planner.scenarios.spacecraft.spacecraft_mission import plan_spectral_survey
        if set(attributes) - {"restarts", "initial_starts_s"}:
            raise PlannerError("SURVEY_CONFIG_INVALID", "Неизвестный параметр поиска обзора")
        if not isinstance(survey, ExperimentIntent) or survey.scenario.scenario != "spacecraft":
            raise PlannerError("SURVEY_CONFIG_INVALID", "Нужен ExperimentIntent обзора spacecraft")
        if survey.scenario.profile.scheduler != "gds":
            raise PlannerError("SURVEY_ENGINE_UNSUPPORTED", "Поиск обзора требует профиля scheduler=gds")
        result = plan_spectral_survey(mission, survey,
            restarts=attributes.get("restarts", 3), initial_starts_s=attributes.get("initial_starts_s"),
            spacecraft_twin=self.engine("twin", survey.scenario),
            control=self.planner.control, progress=self.planner.progress)
        return self.keep(result)


class SaveSurveyBlock(ScenarioTask):
    """Spacecraft: сохранить проверенный обзор вместе с управляющими действиями."""

    TASK = "save_survey_block"

    def run_schedulecandidate(self, obj, attributes):
        """survey_id и окно заданы в intent; сохранённый блок доступен для insert/move."""
        from mission_planner.scenarios.spacecraft.spacecraft_mission import spectral_survey_block
        if set(attributes) != {"survey_id", "start_s", "end_s"}:
            raise PlannerError("SURVEY_CONFIG_INVALID", "Укажите survey_id, start_s и end_s")
        return self.keep(spectral_survey_block(self.planner.materialize(obj), **attributes))


class ImportFixedSession(ScenarioTask):
    """Spacecraft: перенести проверенный svlbi сеанс в согласованное окно миссии."""

    TASK = "import_fixed_session"

    def run_experimentintent(self, obj, attributes):
        """source_schedule_name и session_id ссылаются на проект и календарь миссии."""
        from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
        if (set(attributes) != {"source_schedule_name", "session_id"}
                or any(not isinstance(value, str) or not value for value in attributes.values())):
            raise PlannerError("FIXED_SESSION_INPUT_INVALID", "Укажите source_schedule_name и session_id")
        source = self.planner.materialize(self.planner.project.get_item(attributes["source_schedule_name"]))
        return self.keep(import_fixed_session(self.planner.materialize(obj), source,
            session_id=attributes["session_id"], name="program-with-session",
            engines=self.planner.registry, routines=self.planner.routines))


class InferSession(ScenarioTask):
    """Spacecraft: отдельное изображение КРСДБ из уже полученных миссионных данных."""

    TASK = "infer_session"

    def run_syntheticdataset(self, obj, attributes):
        """session_id выбирает независимый dataset; L3/L4 генерация повторно не запускается."""
        if (set(attributes) != {"session_id"} or not isinstance(attributes["session_id"], str)
                or not attributes["session_id"]):
            raise PlannerError("FIXED_SESSION_INPUT_INVALID", "Укажите session_id")
        obj = self.planner.materialize(obj)
        if obj.scenario.scenario != "spacecraft" or obj.fidelity != "mixed_single_dish_and_visibility":
            raise PlannerError("FIXED_SESSION_INPUT_INVALID", "Выберите измерения общей миссии с КРСДБ")
        raw = obj.arrays.get("svlbi_sessions", {}).get(attributes["session_id"])
        if raw is None:
            raise PlannerError("FIXED_SESSION_UNKNOWN", "В измерениях нет этого сеанса")
        data = raw.clone() if isinstance(raw, SyntheticDataset) else SyntheticDataset.from_dict(raw)
        if data.scenario.scenario != "svlbi":
            raise PlannerError("FIXED_SESSION_CONTEXT_INVALID", "Вложенный dataset должен относиться к svlbi")
        result = self.engine("science", data.scenario).infer(data)
        result.provenance.update(mission_dataset=obj.name, session_id=attributes["session_id"])
        return self.keep(result)


TASKS = (AddTargetOfOpportunity, PlanSurvey, SaveSurveyBlock, ImportFixedSession, InferSession)
