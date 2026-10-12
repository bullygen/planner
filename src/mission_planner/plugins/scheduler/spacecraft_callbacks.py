"""L2 spacecraft/svlbi: SOAP prefix replay и ресурсный forward pass.

GDS хранит в state сериализованный prefix: [1, goal_index, start_s, duration_s,
...]. Отрицательный индекс -(i+1) означает явное перенаведение к цели i.
Это журнал действий, а не притворный checkpoint состояния SOAP. Каждый новый
prefix исполняется из исходного payload; cache относится только к одной задаче.
При компиляции доменов [0] запрашивает номинальную длительность. Физическое
подтверждение происходит при последовательной оценке с начальным переходом.
"""

import math
from copy import deepcopy

import gds
import numpy as np
from scipy.spatial.transform import Rotation

from mission_planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate, TimeWindow
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest
from mission_planner.plugins.scheduler.statistics import count_gds


def transition_action(goal, start_s, duration_s, configuration):
    """Один и тот же явный slew используется в probe и сохранённом расписании."""
    parameters = deepcopy(configuration["transition"]["routine_parameters"])
    parameters.update(soap={"kind": "slew", "quaternion_wxyz": goal.parameters["target_quaternion_wxyz"]},
                      target_quaternion_wxyz=goal.parameters["target_quaternion_wxyz"],
                      pointing_tolerance_rad=goal.parameters["pointing_tolerance_rad"],
                      pointing_at_end=True, produces_observations=False,
                      generated_transition=True, transition_to=goal.name)
    name = f"slew-to-{goal.name}"
    return Action(name=name, goal_id=name, kind="slew", target_id=goal.target_id,
                  start_s=start_s, duration_s=duration_s, resources=["spacecraft"], parameters=parameters)


def goal_for_transition(action):
    """Автоматическое управление — проверяемая цель для общего hard checker."""
    return ObservationGoal(name=action.goal_id, kind=action.kind, target_id=action.target_id,
                           duration_s=action.duration_s, resources=action.resources,
                           windows=[TimeWindow(name="transition-window", start_s=action.start_s,
                                               end_s=action.get_end_s())], parameters=action.parameters)


class SpacecraftCallbacks:
    """Физические providers с явным бюджетом нативных вызовов и причинным prefix."""

    def __init__(self, scenario, goals, twin=None, *, origin_s=0., prefix=None, revalidate_block_configuration=False, planning_quantum_s=None,
                 constraint_goals=None, parallel=False, forecast_end_s=None):
        from mission_planner.plugins.twin.soap_twin import SoapTwin
        from mission_planner.scenarios.spacecraft_post_cryo import validate_post_cryo
        validate_post_cryo(scenario.config)
        self.scenario, self.goals = scenario, goals
        self.constraint_goals = goals if constraint_goals is None else constraint_goals
        from mission_planner.scenarios.spacecraft_preferences import validate
        self.preference_policy = validate(scenario, self.constraint_goals)
        self.origin_s, self.prefix = origin_s, prefix
        self.parallel = parallel
        self.forecast_end_s = scenario.horizon_s if forecast_end_s is None else forecast_end_s
        self.revalidate_block_configuration = revalidate_block_configuration
        self.twin = twin or SoapTwin()
        self.cache = {}
        self.transition_ready = {}
        self.native_evaluations = 0
        self.counters = {"operation_provider_calls": 0, "transition_provider_calls": 0}
        # Полный контекст проверяется один раз. Каждый causal prefix содержит
        # только уже материализованные действия и применимые к ним правила.
        if scenario.config.get('constraints'):
            from mission_planner.domain.preferences import soft_preferences
            from mission_planner.domain.formula_constraints import snapshot_formulas
            from mission_planner.domain.precedence import snapshot_precedences
            context_goals = goals if constraint_goals is None else constraint_goals
            soft_preferences(scenario, context_goals)
            snapshot_formulas(scenario, context_goals)
            snapshot_precedences(scenario, context_goals)
        transition = scenario.config["transition"]
        self.grid = sorted(set(float(v) for v in transition["duration_grid_s"]))
        if not self.grid or any(not math.isfinite(v) or v <= 0 or abs(v / scenario.time_quantum_s - round(v / scenario.time_quantum_s)) > 1e-8 for v in self.grid):
            raise PlannerError("TRANSITION_GRID_INVALID", "Сетка slew должна состоять из положительных кратных time_quantum_s")
        # Физический срок лежит на базовой сетке исполнения, а локальный GDS
        # резервирует ceil(seconds / slot_seconds) слотов. Отбрасывать короткий
        # переход при coarse planning grid нельзя: в остатке идёт idle/hold.
        self.budget = int(transition["max_native_evaluations"])
        if self.budget < 1 or transition["angular_rate_tolerance_rad_s"] <= 0:
            raise PlannerError("TRANSITION_CONFIG_INVALID", "Нужны положительные бюджет и допуск угловой скорости")

    def records(self, state):
        """Восстановить конечные тройки журнала, проверяя его внутренний контракт."""
        if list(state) == [0.]:
            return []
        if not state or state[0] != 1. or (len(state) - 1) % 3:
            raise PlannerError("GDS_STATE_INVALID", "Повреждён журнал prefix replay")
        return [tuple(state[i:i + 3]) for i in range(1, len(state), 3)]

    @staticmethod
    def state(records):
        """GDS принимает finite vector<double>; здесь сохранены только действия."""
        return [1., *(float(value) for record in records for value in record)]

    def replay(self, records, horizon_s, context=(), *, suffix=(), blocks=()):
        """Пересчитать весь prefix, включая idle, ресурсы, наведение и ограничения."""
        from mission_planner.plugins.scheduler.checker import check_schedule
        # GDS возвращает state как double: 0 и 0.0 обозначают один индекс.
        # Нормализация убирает повторный native вызов того же prefix, не округляя время.
        if any(not math.isfinite(record[0]) or int(record[0]) != record[0] for record in records):
            raise PlannerError("GDS_STATE_INVALID", "Индекс цели в prefix должен быть целым")
        records = [(int(index), float(start), float(duration)) for index, start, duration in records]
        key = digest({"records": records, "horizon_s": float(horizon_s), 'context': list(context),
                      'suffix': [a.to_dict() for a in suffix], 'blocks': [b.to_dict() for b in blocks]})
        if key in self.cache:
            return self.cache[key]
        if self.native_evaluations >= self.budget:
            raise PlannerError("COMPUTE_BUDGET", "Исчерпан явный бюджет SOAP prefix replay; допустимость задачи не установлена",
                               native_evaluations=self.native_evaluations)
        actions = [a.clone() for a in self.prefix.actions] if self.prefix else []
        goals = self.prefix.goals.clone() if self.prefix else Goals(name="prefix-goals")
        if self.parallel:
            from mission_planner.plugins.scheduler.spacecraft_parallel import auxiliary
            # Полный duration/clock контракт остаётся неизменным. L3 получает
            # только уже начавшиеся действия и считает их до horizon_s.
            records = [*records, *(record for record in self.records([1., *context])
                        if auxiliary(self.goals[int(record[0])]) and record[1] < horizon_s)]
        for encoded, start_s, duration_s in records:
            index = int(encoded)
            if index != encoded or not -len(self.goals) <= index < len(self.goals):
                raise PlannerError("GDS_STATE_INVALID", "Неверный индекс цели в prefix")
            goal = self.goals[index if index >= 0 else -index - 1]
            if index < 0:
                action = transition_action(goal, start_s, duration_s, self.scenario.config)
                goals.add(goal_for_transition(action))
            else:
                saved = next((a for a in self.scenario.config.get("locked_actions", []) if a["goal_id"] == goal.name), None)
                if saved is not None:
                    action = Action.from_dict(saved)
                    action.set({"start_s": start_s, "duration_s": duration_s})
                else:
                    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                                    start_s=start_s, duration_s=duration_s, resources=goal.resources,
                                    parameters=goal.parameters)
                goals.add(goal.clone())
            actions.append(action)
        # При условной оценке локального repair неизменное будущее также
        # исполняется из изменённого состояния. Старой телеметрии суффикса нет.
        original_goals = {goal.name: goal for goal in self.constraint_goals}
        for saved in suffix:
            actions.append(saved.clone())
            goals.add(original_goals[saved.goal_id].clone())
        from mission_planner.plugins.scheduler.spacecraft_controls import idle_hold_actions
        for hold in idle_hold_actions(actions, self.scenario.config, start_s=self.origin_s, end_s=horizon_s):
            actions.append(hold)
            goals.add(goal_for_transition(hold))
        scenario = self.scenario.clone()
        scenario.horizon_s = max(scenario.time_quantum_s, horizon_s)
        if scenario.config.get('constraints'):
            from mission_planner.domain.formula_constraints import project_snapshot_constraints
            if scenario.scenario == 'spacecraft':
                from mission_planner.scenarios.spacecraft_predicates import retain_predicate_context
                retain_predicate_context(scenario, self.constraint_goals)
            scenario.config['constraints'] = project_snapshot_constraints(scenario.config['constraints'], {a.goal_id for a in actions})
        names = {a.name for a in actions}
        # Будущие locked actions не обязаны присутствовать в prefix. Их сохранение
        # целиком проверяется после декодирования полного плана.
        scenario.config["locked_actions"] = [a for a in scenario.config.get("locked_actions", []) if a["name"] in names]
        for action in actions:
            saved = next((a for a in scenario.config["locked_actions"] if a["name"] == action.name), None)
            if saved:
                action.locked = saved.get("locked", False)
        known_blocks = {b.name: b for b in ([*self.prefix.blocks] if self.prefix else [])}
        known_blocks.update({b.name: b for b in blocks if set(b.action_map.values()) <= names})
        schedule = ScheduleCandidate(name="soap-prefix", scenario=scenario, goals=goals, actions=actions,
                                     blocks=[b.clone() for b in known_blocks.values()])
        checked = check_schedule(schedule, revalidate_block_configuration=self.revalidate_block_configuration,
                                 allow_pending_calibration=True, allow_pending_controls=True,
                                 allow_pending_auxiliary=self.parallel)
        if checked.status != "FEASIBLE":
            # Structural errors are exact, but are not SOAP certificates.
            answer = {"success": False, "final_state": {}, "certificate": key,
                      "violations": [v.code for v in checked.violations]}
        else:
            self.native_evaluations += 1
            result = self.twin.simulate_nominal(checked, scenario.seed)
            from mission_planner.plugins.twin.spacecraft_recovery import data_violations
            data_errors = data_violations(result)
            answer = {"success": result.success and not data_errors, "final_state": result.final_state,
                      "certificate": key, "violations": [v.code for v in [*result.feedback.violations, *data_errors]],
                      "realized_durations": dict(result.feedback.realized_durations)}
            if self.preference_policy is not None:
                from mission_planner.plugins.scheduler.spacecraft_preference_metrics import summarize
                answer['preference_metrics'] = summarize(result, self.constraint_goals, self.preference_policy,
                    origin_s=self.origin_s, locked_actions=self.scenario.config.get('locked_actions', []))
        self.cache[key] = answer
        return answer

    def operation(self, request):
        """Компиляция резервирует duration; последовательная оценка исполняет prefix."""
        self.counters["operation_provider_calls"] += 1
        count_gds(operation_provider_calls=1)
        goal = self.goals[request.after]
        answer = gds.DurationResult()
        answer.seconds = goal.duration_s
        if list(request.state) == [0.] and not (self.parallel and request.context_version):
            answer.status = gds.DurationStatus.FEASIBLE
            answer.certificate = "nominal-duration-only; physical-prefix-evaluation-required"
            return answer
        start = self.origin_s + request.start_seconds
        context = tuple(request.context) if self.parallel else ()
        body = []
        if self.parallel:
            from mission_planner.plugins.scheduler.spacecraft_parallel import auxiliary
            body = [record for record in self.records([1., *context]) if not auxiliary(self.goals[int(record[0])])]
            if auxiliary(goal):
                if body:
                    # Последняя операция корпуса уже проверяет весь хвост с
                    # этими действиями; независимая линия не создаёт новый slew.
                    answer.status = gds.DurationStatus.FEASIBLE
                    answer.certificate = 'auxiliary-covered-by-body-context'
                    return answer
                result = self.replay([], self.forecast_end_s, context)
                answer.status = gds.DurationStatus.FEASIBLE if result['success'] else gds.DurationStatus.INFEASIBLE
                answer.certificate, answer.diagnostic = result['certificate'], ', '.join(result['violations'])
                return answer
        prior_records = self.records(request.state)
        key = (request.after, tuple(prior_records), context)
        ready = self.transition_ready.get(key)
        if ready is not None and start < ready[0] - 1e-8:
            # GDS вызывает duration даже после доказанного нарушения размещения
            # transition. Это структурный отказ по уже измеренному сроку,
            # а не новый native сертификат действия без нужного перенаведения.
            answer.status = gds.DurationStatus.INFEASIBLE
            answer.certificate = ready[1]
            answer.diagnostic = "Подтверждённое перенаведение не помещается до начала действия"
            return answer
        records = [*prior_records, (request.after, start, goal.duration_s)]
        horizon = start + goal.duration_s
        if body and request.after == max(body, key=lambda record: (record[1], record[0]))[0]:
            horizon = self.forecast_end_s
        result = self.replay(records, horizon, context)
        answer.status = gds.DurationStatus.FEASIBLE if result["success"] else gds.DurationStatus.INFEASIBLE
        answer.certificate, answer.diagnostic = result["certificate"], ", ".join(result["violations"])
        if result["success"]:
            answer.end_state = self.state(records)
        return answer

    def aligned(self, state, goal):
        """Нулевой переход допустим по quaternion и фактической угловой скорости."""
        quaternion, rate = state.get("quaternion_wxyz"), state.get("angular_velocity_body_rad_s")
        if quaternion is None or rate is None:
            return False
        error = (Rotation.from_quat(goal.parameters["target_quaternion_wxyz"], scalar_first=True).inv() *
                 Rotation.from_quat(quaternion, scalar_first=True)).magnitude()
        return bool(error <= goal.parameters["pointing_tolerance_rad"] and
                    np.linalg.norm(rate) <= self.scenario.config["transition"]["angular_rate_tolerance_rad_s"])

    def transition(self, request):
        """Проверять сроки заданной сетки; не выдавать их за continuous minimum."""
        self.counters["transition_provider_calls"] += 1
        count_gds(transition_provider_calls=1)
        answer, goal = gds.DurationResult(), self.goals[request.after]
        records = self.records(request.state)
        context = tuple(request.context) if self.parallel else ()
        start = self.origin_s + request.start_seconds
        answer.seconds, answer.end_state = 0., self.state(records)
        # Service/explicit slew не получают дополнительный автоматически созданный slew.
        if (goal.parameters.get("target_quaternion_wxyz") is None
                or goal.parameters.get("soap", {}).get("kind") == "slew"):
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, "no-automatic-pointing-request"
            return answer
        if start == 0 and not records and (self.prefix is None or not self.prefix.actions):
            initial = self.scenario.config["soap_payload"]["spacecraft"]
            state = {"quaternion_wxyz": initial["quaternion"], "angular_velocity_body_rad_s": initial["angular_velocity"]}
            prior_success = True
        else:
            prior = self.replay(records, start, context)
            state, prior_success = prior["final_state"], prior["success"]
        if prior_success and self.aligned(state, goal):
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, "actual-state-already-aligned"
            return answer
        for duration in self.grid:
            if start + duration > self.scenario.horizon_s:
                continue
            candidate = [*records, (-request.after - 1, start, duration)]
            result = self.replay(candidate, start + duration, context)
            if result["success"] and self.aligned(result["final_state"], goal):
                answer.seconds, answer.status = duration, gds.DurationStatus.FEASIBLE
                answer.end_state, answer.certificate = self.state(candidate), result["certificate"]
                self.transition_ready[(request.after, tuple(records), context)] = (start + duration, result["certificate"])
                return answer
        answer.status, answer.diagnostic = gds.DurationStatus.INFEASIBLE, "SOAP не подтвердил ни один срок заданной сетки"
        return answer


def install_callbacks(problem, scenario, goals, twin=None, *, origin_s=0., prefix=None, revalidate_block_configuration=False, planning_quantum_s=None,
                      operation_wrapper=None, constraint_goals=None, parallel=False, forecast_end_s=None):
    """Провайдеры остаются в compiled GDS, удерживая только cache одной задачи."""
    callbacks = SpacecraftCallbacks(scenario, goals, twin, origin_s=origin_s, prefix=prefix,
                                   revalidate_block_configuration=revalidate_block_configuration, planning_quantum_s=planning_quantum_s,
                                   constraint_goals=constraint_goals, parallel=parallel, forecast_end_s=forecast_end_s)
    if parallel:
        from mission_planner.plugins.scheduler.spacecraft_parallel import install_context
        install_context(problem, goals, origin_s=origin_s, quantum_s=problem.slot_seconds)
    operation = operation_wrapper(callbacks.operation) if operation_wrapper else callbacks.operation
    problem.set_duration_provider(operation, "spacecraft-prefix-v2")
    problem.set_transition_provider(callbacks.transition, "spacecraft-prefix-v2", True)
    return callbacks
