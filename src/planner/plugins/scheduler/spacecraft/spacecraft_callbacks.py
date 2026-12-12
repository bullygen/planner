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

from planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate, TimeWindow, Violation
from planner.errors import PlannerError
from planner.storage.local_project_store import digest
from planner.plugins.scheduler.optimization.statistics import count_gds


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
        self.scenario, self.goals = scenario, goals
        self.constraint_goals = goals if constraint_goals is None else constraint_goals
        from planner.plugins.scheduler.spacecraft.preference_contract import validate
        self.preference_policy = validate(scenario, self.constraint_goals)
        self.origin_s, self.prefix = origin_s, prefix
        self.parallel = parallel
        self.forecast_end_s = scenario.horizon_s if forecast_end_s is None else forecast_end_s
        self.revalidate_block_configuration = revalidate_block_configuration
        if twin is None:
            from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
            twin = SoapTwin()
        self.twin = twin
        self.cache = {}
        self.transition_ready = {}
        self.transition_measurements = {}
        self.latest_exposure_start_s = {}
        self._model_identity = None
        self._identity_observed = False
        self.duration_hints = {}
        self.violation_codes = set()
        self.unconfirmed_statuses = set()
        self.budget_error = None
        self.native_evaluations = 0
        self.counters = {"operation_provider_calls": 0, "transition_provider_calls": 0}
        # Полный контекст проверяется один раз. Каждый causal prefix содержит
        # только уже материализованные действия и применимые к ним правила.
        if scenario.config.get('constraints'):
            from planner.domain.preferences import soft_preferences
            from planner.domain.formula_constraints import snapshot_formulas
            from planner.domain.precedence import snapshot_precedences
            soft_preferences(scenario, self.constraint_goals)
            snapshot_formulas(scenario, self.constraint_goals)
            snapshot_precedences(scenario, self.constraint_goals)
        transition = scenario.config.get("transition")
        if not isinstance(transition, dict):
            raise PlannerError("TRANSITION_CONFIG_INVALID", "Нужна конфигурация переходов")
        grid = transition.get("duration_grid_s")
        def positive(value):
            try:
                return type(value) in (int, float) and math.isfinite(value) and value > 0
            except OverflowError:
                return False
        if grid is not None and (not isinstance(grid, (list, tuple)) or not grid or not all(positive(value) for value in grid)):
            raise PlannerError("TRANSITION_GRID_INVALID", "Нужна конечная положительная сетка сроков")
        self.grid = sorted(set(float(v) for v in (grid or ())))
        if any(not math.isfinite(v) or v <= 0 or abs(v / scenario.time_quantum_s - round(v / scenario.time_quantum_s)) > 1e-8 for v in self.grid):
            raise PlannerError("TRANSITION_GRID_INVALID", "Сетка slew должна состоять из положительных кратных time_quantum_s")
        # Физический срок лежит на базовой сетке исполнения, а локальный GDS
        # резервирует ceil(seconds / slot_seconds) слотов. Отбрасывать короткий
        # переход при coarse planning grid нельзя: в остатке идёт idle/hold.
        self.budget = transition.get("max_native_evaluations")
        if type(self.budget) is not int or self.budget < 1 or not positive(transition.get("angular_rate_tolerance_rad_s")):
            raise PlannerError("TRANSITION_CONFIG_INVALID", "Нужны положительные бюджет и допуск угловой скорости")

    def model_identity(self):
        """Переиспользовать физический ответ только при явно объявленных входах twin."""
        provider = getattr(self.twin, "transition_cache_identity", None)
        if callable(provider):
            model = provider(self.scenario)
        else:
            provider = getattr(self.twin, "provenance_inputs", None)
            model = provider() if callable(provider) else None
        if model is None:
            return None
        goals = [goal.to_dict() for goal in self.goals]
        return digest({"model": model, "twin_type": type(self.twin).__module__ + "." + type(self.twin).__qualname__,
                       "scenario": self.scenario.to_dict(), "goals": goals,
                       "constraint_goals": goals if self.constraint_goals is self.goals else [goal.to_dict() for goal in self.constraint_goals],
                       "prefix": self.prefix.to_dict() if self.prefix is not None else None,
                       "origin_s": self.origin_s, "forecast_end_s": self.forecast_end_s,
                       "parallel": self.parallel, "revalidate": self.revalidate_block_configuration})

    def assert_model_unchanged(self):
        """Остановить изменённый input задачи: внутренний кэш GDS тоже мог его видеть."""
        identity = self.model_identity()
        if self._identity_observed and identity != self._model_identity:
            self.cache.clear()
            self.transition_ready.clear()
            raise PlannerError("PROVENANCE_INPUT_CHANGED", "Модель, эпоха или файлы изменились внутри поиска L2")
        self._model_identity, self._identity_observed = identity, True
        return identity

    @staticmethod
    def duration_status(result):
        """Сбой вычисления не является доказательством физической невозможности."""
        if result["success"]:
            return gds.DurationStatus.FEASIBLE
        if result.get("computation_status") == "TIMEOUT":
            return gds.DurationStatus.TIMEOUT
        if result.get("computation_status") not in ("SUCCESS", "INFEASIBLE", "STRUCTURAL_INVALID"):
            return gds.DurationStatus.UNKNOWN
        return gds.DurationStatus.INFEASIBLE

    def records(self, state):
        """Восстановить конечные тройки журнала, проверяя его внутренний контракт."""
        if list(state) == [0.]:
            return []
        if not state or state[0] != 1. or (len(state) - 1) % 3:
            raise PlannerError("GDS_STATE_INVALID", "Повреждён журнал prefix replay")
        return [tuple(state[i:i + 3]) for i in range(1, len(state), 3)]

    def _placements(self, context):
        return [(self._index(i), start, duration) for i, start, duration in self.records([1., *context])]

    def _index(self, value, *, allow_slew=False):
        lower = -len(self.goals) if allow_slew else 0
        if not lower <= value < len(self.goals) or int(value) != value:
            raise PlannerError("GDS_STATE_INVALID", "Неверный индекс цели в журнале или размещении GDS")
        return int(value)

    @staticmethod
    def state(records):
        """GDS принимает finite vector<double>; здесь сохранены только действия."""
        return [1., *(float(value) for record in records for value in record)]

    def replay(self, records, horizon_s, context=(), *, suffix=(), blocks=(), evidence=False, measurement_start_s=0., duration_only=False):
        """Пересчитать весь prefix, включая idle, ресурсы, наведение и ограничения."""
        from planner.plugins.scheduler.checker import check_schedule
        # GDS возвращает state как double: 0 и 0.0 обозначают один индекс.
        # Нормализация убирает повторный native вызов того же prefix, не округляя время.
        records = [(self._index(i, allow_slew=True), float(start), float(duration)) for i, start, duration in records]
        placements = self._placements(context) if self.parallel else ()
        identity = self.assert_model_unchanged()
        key = digest({"records": records, "horizon_s": float(horizon_s), 'context': list(context),
                      'suffix': [a.to_dict() for a in suffix], 'blocks': [b.to_dict() for b in blocks],
                      'model_identity': identity, 'evidence': evidence, 'measurement_start_s': measurement_start_s,
                      **({'duration_only': True} if duration_only else {})})
        if identity is not None and key in self.cache:
            return self.cache[key]
        if self.native_evaluations >= self.budget:
            self.budget_error = PlannerError("COMPUTE_BUDGET",
                "Исчерпан явный бюджет SOAP prefix replay; допустимость задачи не установлена",
                native_evaluations=self.native_evaluations)
            raise self.budget_error
        actions = [a.clone() for a in self.prefix.actions] if self.prefix else []
        goals = self.prefix.goals.clone() if self.prefix else Goals(name="prefix-goals")
        if self.parallel:
            from planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary
            # Полный duration/clock контракт остаётся неизменным. L3 получает
            # только уже начавшиеся действия и считает их до horizon_s.
            records.extend(record for record in placements if record[1] < horizon_s and auxiliary(self.goals[record[0]]))
        locked_by_goal, locked_by_name = {}, {}
        for saved in self.scenario.config.get("locked_actions", []):
            locked_by_goal.setdefault(saved["goal_id"], saved)
            locked_by_name.setdefault(saved["name"], saved)
        for index, start_s, duration_s in records:
            goal = self.goals[index if index >= 0 else -index - 1]
            if index < 0:
                action = transition_action(goal, start_s, duration_s, self.scenario.config)
                goals.add(goal_for_transition(action))
            else:
                saved = locked_by_goal.get(goal.name)
                if saved is not None:
                    action = Action.from_dict(saved)
                    action.set({"start_s": start_s, "duration_s": duration_s})
                else:
                    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                                    start_s=start_s, duration_s=duration_s, resources=goal.resources,
                                    parameters=goal.parameters)
                goals.add(goal)
            actions.append(action)
        # При условной оценке локального repair неизменное будущее также
        # исполняется из изменённого состояния. Старой телеметрии суффикса нет.
        if suffix:
            original_goals = {goal.name: goal for goal in self.constraint_goals}
            for saved in suffix:
                actions.append(saved.clone())
                goals.add(original_goals[saved.goal_id])
        from planner.plugins.scheduler.spacecraft.spacecraft_controls import idle_hold_actions
        for hold in idle_hold_actions(actions, self.scenario.config, start_s=self.origin_s, end_s=horizon_s):
            actions.append(hold)
            goals.add(goal_for_transition(hold))
        scenario = self.scenario.clone()
        scenario.horizon_s = max(scenario.time_quantum_s, horizon_s)
        if scenario.config.get('constraints'):
            from planner.domain.formula_constraints import project_snapshot_constraints
            if scenario.scenario == 'spacecraft':
                from planner.plugins.scheduler.spacecraft.spacecraft_predicates import retain_predicate_context
                retain_predicate_context(scenario, self.constraint_goals)
            scenario.config['constraints'] = project_snapshot_constraints(scenario.config['constraints'], {a.goal_id for a in actions})
        names = {a.name for a in actions}
        # Будущие locked actions не обязаны присутствовать в prefix. Их сохранение
        # целиком проверяется после декодирования полного плана.
        scenario.config["locked_actions"] = [a for a in scenario.config.get("locked_actions", []) if a["name"] in names]
        for action in actions:
            saved = locked_by_name.get(action.name)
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
                      "computation_status": "STRUCTURAL_INVALID", "model_identity": identity,
                      "violations": [v.code for v in checked.violations]}
        else:
            self.native_evaluations += 1
            result = self.twin.simulate_nominal(checked, scenario.seed)
            from planner.plugins.twin.spacecraft.spacecraft_recovery import data_violations
            data_errors = data_violations(result)
            from planner.domain.simulation import native_result_view
            native = native_result_view(result.provenance.get("soap_result"))
            computation = native.get("status", "SUCCESS" if result.success else "INFEASIBLE")
            missing_evidence = {"1225_SOAP_OUTPUT_INVALID", "1230_SOAP_TRACE_INCOMPLETE", "1495_TELEMETRY_MISSING",
                                "0353_DUMP_TELEMETRY_MISSING", "1314_STABILIZATION_TELEMETRY_MISSING",
                                "0742_MOUNT_DYNAMICS_UNKNOWN", "1195_SHIELD_GEOMETRY_UNCONFIRMED"}
            if computation == "SUCCESS" and any(v.severity == "unknown" or v.code in missing_evidence
                                                 for v in result.feedback.violations):
                computation = "OUTPUT_INVALID"
            answer = {"success": result.success and not data_errors, "final_state": result.final_state,
                      "computation_status": computation, "model_identity": identity,
                      "certificate": key, "violations": [v.code for v in [*result.feedback.violations, *data_errors]],
                      "realized_durations": dict(result.feedback.realized_durations)}
            if computation not in ("SUCCESS", "INFEASIBLE"):
                answer["success"] = False
                self.unconfirmed_statuses.add(computation)
            if evidence or duration_only:
                from planner.plugins.twin.spacecraft.spacecraft_transition import native_evidence
                answer["evidence"] = native_evidence(result)
            if duration_only:
                encoded, begin, _ = next(record for record in reversed(records) if record[0] < 0)
                goal = self.goals[-int(encoded)-1]
                row = self._duration_measurement(answer, goal)
                if row is not None and row["is_observed"]:
                    ready = self._first_settled_sample(result.telemetry, goal, begin + row["native_reported_duration_s"])
                    if ready is not None:
                        answer["sampled_ready_duration_s"] = ready - begin
            if evidence:
                from planner.plugins.twin.spacecraft.spacecraft_transition import sampled_margins
                answer["margins"] = sampled_margins(result, start_s=measurement_start_s)
                answer["violation_details"] = [v.to_dict() for v in [*result.feedback.violations, *data_errors]]
                answer["schedule"] = checked.to_dict()
            if self.preference_policy is not None:
                from planner.plugins.scheduler.spacecraft.spacecraft_preference_metrics import summarize
                answer['preference_metrics'] = summarize(result, self.constraint_goals, self.preference_policy,
                    origin_s=self.origin_s, locked_actions=self.scenario.config.get('locked_actions', []))
        self.assert_model_unchanged()
        self.violation_codes.update(answer["violations"])
        if answer["computation_status"] in ("SUCCESS", "INFEASIBLE", "STRUCTURAL_INVALID"):
            for name, duration in answer.get("realized_durations", {}).items():
                self.duration_hints[name] = max(self.duration_hints.get(name, 0.), duration)
            if identity is not None:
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
        if self._identity_observed:
            self.assert_model_unchanged()
        start = self.origin_s + request.start_seconds
        context = tuple(request.context) if self.parallel else ()
        body = []
        if self.parallel:
            from planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary
            body = [record for record in self._placements(context) if not auxiliary(self.goals[record[0]])]
            if auxiliary(goal):
                if body:
                    # Последняя операция корпуса уже проверяет весь хвост с
                    # этими действиями; независимая линия не создаёт новый slew.
                    answer.status = gds.DurationStatus.FEASIBLE
                    answer.certificate = 'auxiliary-covered-by-body-context'
                    return answer
                result = self.replay([], self.forecast_end_s, context)
                answer.status = self.duration_status(result)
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
        answer.status = self.duration_status(result)
        answer.certificate, answer.diagnostic = result["certificate"], ", ".join(result["violations"])
        if result["success"]:
            answer.end_state = self.state(records)
        return answer

    def aligned(self, state, goal):
        """Нулевой переход допустим по quaternion и фактической угловой скорости."""
        quaternion, rate = state.get("quaternion_wxyz"), state.get("angular_velocity_body_rad_s")
        if (not isinstance(quaternion, (list, tuple)) or len(quaternion) != 4
                or not isinstance(rate, (list, tuple)) or len(rate) != 3
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in (*quaternion, *rate))
                or abs(math.sqrt(sum(value * value for value in quaternion)) - 1.) > 1e-6):
            return False
        error = (Rotation.from_quat(goal.parameters["target_quaternion_wxyz"], scalar_first=True).inv() *
                 Rotation.from_quat(quaternion, scalar_first=True)).magnitude()
        return bool(error <= goal.parameters["pointing_tolerance_rad"] and
                    np.linalg.norm(rate) <= self.scenario.config["transition"]["angular_rate_tolerance_rad_s"])

    def _first_settled_sample(self, telemetry, goal, earliest_s):
        """Find a common native output timestamp satisfying both pointing tolerances."""
        attitudes = {row["time_s"]: row for row in telemetry if row.get("table") == "ephemeris"
                     and row["time_s"] >= earliest_s - 1e-8}
        for row in telemetry:
            if row.get("table") != "telemetry":
                continue
            attitude = attitudes.get(row["time_s"])
            if attitude is None:
                continue
            state = {"quaternion_wxyz": [attitude.get("quat_" + axis) for axis in "wxyz"],
                     "angular_velocity_body_rad_s": [row.get("omega_" + axis) for axis in "xyz"]}
            if self.aligned(state, goal):
                return row["time_s"]
        return None

    @staticmethod
    def _duration_measurement(result, goal):
        native = result.get("evidence", {})
        matches = [row for row in native.get("action_durations", [])
                   if row["goal_id"] == "slew-to-" + goal.name]
        if (len(matches) == 1 and native.get("inputs_unchanged") is True
                and native.get("binary_hash") and native.get("run_id")):
            return {**matches[0], "native_run_id": native["run_id"], "binary_hash": native["binary_hash"]}
        return None

    def transition(self, request):
        placements = request.context if self.parallel or not self.grid else ()
        return self._turn(request.after, self.origin_s + request.start_seconds, self.records(request.state), placements)

    def _turn(self, after, start, records, placements):
        """Измерить время наведения в SOAP и проверить состояние в конце резерва."""
        self.counters["transition_provider_calls"] += 1
        count_gds(transition_provider_calls=1)
        answer, goal = gds.DurationResult(), self.goals[after]
        if self._identity_observed:
            self.assert_model_unchanged()
        context = tuple(placements) if self.parallel else ()
        answer.seconds, answer.end_state = 0., self.state(records)
        # Service/explicit slew не получают дополнительный автоматически созданный slew.
        if (goal.parameters.get("target_quaternion_wxyz") is None
                or goal.parameters.get("soap", {}).get("kind") == "slew"):
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, "no-automatic-pointing-request"
            return answer
        if start == 0 and not records and (self.prefix is None or not self.prefix.actions):
            initial = self.scenario.config["soap_payload"]["spacecraft"]
            state = {"quaternion_wxyz": initial["quaternion"], "angular_velocity_body_rad_s": initial["angular_velocity"]}
        else:
            prior = self.replay(records, start, context)
            state = prior["final_state"]
            if not prior["success"]:
                answer.status = self.duration_status(prior)
                answer.certificate, answer.diagnostic = prior["certificate"], ", ".join(prior["violations"])
                return answer
        if self.aligned(state, goal):
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, "actual-state-already-aligned"
            return answer
        measured = not self.grid
        durations = self.grid
        if measured:
            # A turn must leave room for the following exposure in its window.
            # SOAP measures the maneuver and settling within that available time.
            quantum = self.scenario.time_quantum_s
            deadline = self.latest_exposure_start_s.get(goal.name, self.scenario.horizon_s)
            # The proposed exposure already has a start in this GDS candidate.
            # Reserve only the time available before it for the physical turn.
            for index, placed_start, _ in self._placements(placements):
                if index == after:
                    deadline = min(deadline, placed_start)
                    break
            envelope = quantum * math.floor((deadline - start) / quantum + 1e-8)
            if envelope <= 0.:
                answer.status, answer.diagnostic = gds.DurationStatus.INFEASIBLE, "Для перенаведения до действия нет времени"
                return answer
            probe = self.replay([*records, (-after-1, start, envelope)], start+envelope, context, duration_only=True)
            row = self._duration_measurement(probe, goal)
            if row is None:
                if probe["computation_status"] == "STRUCTURAL_INVALID":
                    answer.status, answer.diagnostic = gds.DurationStatus.INFEASIBLE, ", ".join(probe["violations"])
                else:
                    answer.status, answer.diagnostic = gds.DurationStatus.UNKNOWN, "1216_SOAP_DURATION_EVIDENCE_MISSING"
                return answer
            if not row["is_observed"]:
                answer.status = self.duration_status(probe) if not probe["success"] else gds.DurationStatus.UNKNOWN
                answer.diagnostic = ", ".join(probe["violations"]) or "1218_SOAP_DURATION_UNCONFIRMED"
                return answer
            seconds = row["native_reported_duration_s"]
            durations = [max(1, math.ceil(seconds/quantum-1e-8)) * quantum]
            # Completing the slew may precede settling to the angular-rate limit.
            # Only a timestamp sampled by this actual rollout can extend the reservation.
            if "sampled_ready_duration_s" in probe:
                settled = quantum * math.ceil(probe["sampled_ready_duration_s"]/quantum-1e-8)
                if settled > durations[0]:
                    durations.append(settled)
        for duration in durations:
            if start + duration > self.scenario.horizon_s:
                continue
            candidate = [*records, (-after - 1, start, duration)]
            result = self.replay(candidate, start + duration, context, duration_only=measured)
            if self.duration_status(result) not in (gds.DurationStatus.FEASIBLE, gds.DurationStatus.INFEASIBLE):
                answer.status = self.duration_status(result)
                answer.certificate, answer.diagnostic = result["certificate"], ", ".join(result["violations"])
                return answer
            if result["success"] and self.aligned(result["final_state"], goal):
                if measured:
                    row = self._duration_measurement(result, goal)
                    if row is None or not row["is_observed"]:
                        answer.status, answer.diagnostic = gds.DurationStatus.UNKNOWN, "1218_SOAP_DURATION_UNCONFIRMED"
                        return answer
                    self.transition_measurements[result["certificate"]] = row
                answer.seconds, answer.status = duration, gds.DurationStatus.FEASIBLE
                answer.end_state, answer.certificate = self.state(candidate), result["certificate"]
                self.transition_ready[(after, tuple(records), context)] = (start + duration, result["certificate"])
                return answer
        answer.status = gds.DurationStatus.INFEASIBLE
        answer.diagnostic = "SOAP не подтвердил наведение в выделенное время"
        return answer


def complete_projected_pointing(local, twin):
    """Measure turns in execution order while preserving the joint science and contact times."""
    from planner.plugins.scheduler.spacecraft.spacecraft_controls import idle_hold_actions
    from planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary

    goals = local.goals.get_items()
    indices = {g.name: i for i, g in enumerate(goals)}
    actions = sorted(local.actions, key=lambda a: (a.start_s, a.name))
    auxiliary_actions = [a for a in actions if auxiliary(a)]
    callbacks = SpacecraftCallbacks(local.scenario, goals, twin, parallel=bool(auxiliary_actions))
    records, turns = [], []
    previous_end = 0.
    for action in actions:
        if auxiliary(action):
            continue
        index = indices[action.goal_id]
        if action.parameters.get("target_quaternion_wxyz") is not None:
            # A contact starting after this observing slot belongs to a later
            # prefix. If the slot moves after feedback those contacts move too.
            context = [value for a in auxiliary_actions if a.start_s < action.start_s
                       for value in (indices[a.goal_id], a.start_s, a.duration_s)]
            duration = callbacks._turn(index, previous_end, records, context)
            if duration.status != gds.DurationStatus.FEASIBLE:
                return [], Violation(name="projected-slew", code="1418_SYSTEM_POINTING_UNCONFIRMED",
                    message=duration.diagnostic or "Двойник не подтвердил наведение по предшествующим действиям",
                    activity_ids=[action.goal_id],
                    severity="hard" if duration.status == gds.DurationStatus.INFEASIBLE else "unknown")
            earliest = previous_end + duration.seconds
            if earliest > action.start_s + 1e-8:
                return [], Violation(name="projected-slew", code="1417_SYSTEM_POINTING_GAP",
                    message="До экспозиции не хватает времени для измеренного поворота",
                    activity_ids=[action.goal_id], observed={"available_s": action.start_s-previous_end,
                        "required_s": duration.seconds, "earliest_start_s": earliest})
            if duration.seconds:
                turn = transition_action(goals[index], previous_end, duration.seconds, local.scenario.config)
                measurement = dict(callbacks.transition_measurements[duration.certificate])
                # The native execution archives its own run receipt. The plan retains the stable
                # measurement and binary so repeated validation yields the same schedule identity.
                measurement.pop("native_run_id")
                turn.provenance["native_duration"] = measurement
                turns.append(turn)
                records.append((-index-1, previous_end, duration.seconds))
        records.append((index, action.start_s, action.duration_s))
        previous_end = action.get_end_s()
    controls = turns + idle_hold_actions([*actions, *turns], local.scenario.config)
    for control in controls:
        local.goals.add(goal_for_transition(control))
    local.actions = sorted([*actions, *controls], key=lambda a: (a.start_s, a.name))
    return [control.to_dict() for control in controls], None


def install_callbacks(problem, scenario, goals, twin=None, *, origin_s=0., prefix=None, revalidate_block_configuration=False, planning_quantum_s=None,
                      operation_wrapper=None, constraint_goals=None, parallel=False, forecast_end_s=None):
    """Провайдеры остаются в compiled GDS, удерживая только cache одной задачи."""
    callbacks = SpacecraftCallbacks(scenario, goals, twin, origin_s=origin_s, prefix=prefix,
                                   revalidate_block_configuration=revalidate_block_configuration, planning_quantum_s=planning_quantum_s,
                                   constraint_goals=constraint_goals, parallel=parallel, forecast_end_s=forecast_end_s)
    for goal in goals:
        end = max((w.end_s for w in goal.windows), default=callbacks.forecast_end_s)
        callbacks.latest_exposure_start_s[goal.name] = min(end, callbacks.forecast_end_s) - goal.duration_s
    if parallel or not callbacks.grid and any(goal.parameters.get('target_quaternion_wxyz') is not None for goal in goals):
        from planner.plugins.scheduler.spacecraft.spacecraft_parallel import install_context
        install_context(problem, goals, origin_s=origin_s, quantum_s=problem.slot_seconds)

    def bounded(provider):
        def evaluate(request):
            try:
                return provider(request)
            except PlannerError as error:
                if error is not callbacks.budget_error:
                    raise
                callbacks.unconfirmed_statuses.add('TIMEOUT')
                callbacks.violation_codes.add(error.code)
                answer = gds.DurationResult()
                answer.status, answer.diagnostic = gds.DurationStatus.TIMEOUT, str(error)
                answer.end_state = request.state
                return answer
        return evaluate

    operation = operation_wrapper(callbacks.operation) if operation_wrapper else callbacks.operation
    problem.set_duration_provider(bounded(operation), "spacecraft-prefix-v2")
    problem.set_transition_provider(bounded(callbacks.transition), "spacecraft-prefix-v2", True)
    return callbacks
