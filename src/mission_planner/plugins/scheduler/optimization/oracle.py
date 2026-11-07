"""Связь публичного GDS с произвольным L3 через одну функцию bridge(query, context).

Ядро хранит историю команд, кэш и единицы секунд. Функция модуля задаёт
типовую физическую пробу и смысл её результата; собственных уравнений здесь нет.
"""
import math
from dataclasses import dataclass

import gds

from mission_planner.app.functional_modules import _function_identity
from mission_planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate, TimeWindow
from mission_planner.domain.dynamics import checked_twin_result
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.runtime_budget import check_budget
from mission_planner.storage.local_project_store import digest


@dataclass(frozen=True)
class OracleDecision:
    """Ответ переводчика: время в SI, результат пробы и при необходимости команда перехода."""
    seconds: float
    status: str = 'FEASIBLE'
    execution: object = None
    action: Action | None = None
    diagnostic: str = ''


@dataclass(frozen=True)
class GdsQuery:
    """Смысл запроса GDS и готовая типовая программа от исходной эпохи."""
    phase: str
    goal: ObservationGoal
    start_s: float
    duration_s: float
    schedule: ScheduleCandidate


class ProbeContext:
    """Один callback; только вызванный выбранный L3 может подтвердить operation."""
    def __init__(self, owner):
        self.owner = owner
        self.receipts = {}

    def simulate(self, trial, *, forecast=False):
        """Запустить полную типовую программу или объявленный прогноз неполной."""
        owner = self.owner
        check_budget()
        if owner.counters['native_prefix_evaluations'] >= owner.max_evaluations:
            owner.budget_exhausted = True
            raise PlannerError('ORACLE_BUDGET_EXHAUSTED', 'Исчерпан бюджет физических проб')
        supplied = trial.clone()
        if supplied.scenario.scenario not in owner.twin.spec.scenarios:
            raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Типовая программа не поддерживается выбранным L3')
        if forecast:
            function = getattr(owner.twin, 'forecast_prefix', None)
            if not callable(function) or owner.twin.spec.capabilities.get('planning_prefix') is False:
                raise PlannerError('TWIN_FORECAST_UNSUPPORTED', 'Нужен объявленный forecast_prefix')
        else:
            from mission_planner.plugins.scheduler.checker import check_schedule
            supplied = check_schedule(supplied, dynamics=False)
            require_checked(supplied)
            function = owner.twin.simulate_nominal
        identity = schedule_hash(supplied)
        owner.counters['native_prefix_evaluations'] += 1
        result = function(supplied, seed=supplied.scenario.seed)
        checked_twin_result(result, supplied, expected_hash=identity)
        self.receipts[id(result)] = {'identity': identity, 'success': result.success,
            'codes': tuple(violation.code for violation in result.feedback.violations)}
        return result

    def decision(self, seconds, execution=None, *, action=None, unknown_codes=()):
        """Перевести подтверждённый ответ; неизвестный исход не становится INFEASIBLE."""
        if execution is None:
            return OracleDecision(seconds, action=action)
        receipt = self.receipts.get(id(execution))
        if receipt is None:
            raise PlannerError('ORACLE_RESULT_UNCONFIRMED', 'Нужен результат context.simulate этого вызова')
        status = ('FEASIBLE' if receipt['success'] else 'UNKNOWN'
                  if set(unknown_codes) & set(receipt['codes']) else 'INFEASIBLE')
        return OracleDecision(seconds, status, execution, action, ', '.join(receipt['codes']))


class GdsOracleAdapter:
    """Готовый GdsDynamicsAdapter; пользователь пишет только функцию bridge."""
    IMPLEMENTATION_PACKAGES = ('asc-gds',)

    def __init__(self, bridge, *, max_evaluations=100, resource_name='Состояние двойника', budget_path=()):
        if not callable(bridge) or type(max_evaluations) is not int or max_evaluations < 1:
            raise PlannerError('ORACLE_CONFIG_INVALID', 'Нужны функция связи и положительный бюджет проб')
        self.bridge, self.max_evaluations, self.resource_name = bridge, max_evaluations, resource_name
        self.budget_path = tuple(budget_path)

    def provenance_inputs(self):
        return {'bridge': _function_identity(self.bridge), 'max_evaluations': self.max_evaluations,
                'resource_name': self.resource_name, 'budget_path': list(self.budget_path)}

    def prepare(self, scenario, goals, **context):
        return _ReplayContext(self, scenario, goals, **context)


class _ReplayContext:
    initial_state = (0.0,)

    def __init__(self, adapter, scenario, goals, *, twin, origin_s, planning_quantum_s,
                 prefix, forecast_end_s, constraint_goals):
        self.adapter, self.scenario, self.goals, self.twin = adapter, scenario, goals, twin
        self.origin_s, self.forecast_end_s = origin_s, forecast_end_s
        self.max_evaluations, self.resource_name = adapter.max_evaluations, adapter.resource_name
        if adapter.budget_path:
            value = scenario.config
            try:
                for key in adapter.budget_path:
                    value = value[key]
            except (KeyError, TypeError) as error:
                raise PlannerError('ORACLE_CONFIG_INVALID', 'Нет объявленного бюджета физических проб') from error
            if type(value) is not int or not 1 <= value <= adapter.max_evaluations:
                raise PlannerError('ORACLE_CONFIG_INVALID', 'Бюджет проб должен лежать в пределах адаптера')
            self.max_evaluations = value
        self.counters = {'operation_provider_calls': 0, 'transition_provider_calls': 0,
                         'native_prefix_evaluations': 0, 'cache_hits': 0}
        self.cache, self.exports, self.violation_codes = {}, {}, set()
        self.budget_exhausted = False
        self.base_actions = [action.clone() for action in prefix.actions] if prefix is not None else []
        self.base_goals = {goal.name: goal.clone() for goal in constraint_goals}
        self.base_goals.update({goal.name: goal.clone() for goal in goals})
        if prefix is not None:
            self.base_goals.update({goal.name: goal.clone() for goal in prefix.goals.get_items()})
        self.states = [([], {})]
        self.state_keys = {digest({'actions': [], 'goals': {}}): 0}
        self.identity = self._identity()

    def _identity(self):
        return digest({'scenario': self.scenario.to_dict(), 'goals': [goal.to_dict() for goal in self.goals],
            'prefix': [action.to_dict() for action in self.base_actions], 'twin': self.twin.spec.to_dict(),
            'adapter': self.adapter.provenance_inputs()})

    def assert_model_unchanged(self):
        if self._identity() != self.identity:
            raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Входы физического поиска изменились')

    def _state(self, vector):
        values = list(vector)
        if values == [0.]:
            return self.states[0]
        if (len(values) != 2 or values[0] != 1. or not math.isfinite(values[1])
                or int(values[1]) != values[1] or not 0 <= int(values[1]) < len(self.states)):
            raise PlannerError('ORACLE_STATE_INVALID', 'Неизвестная история команд GDS')
        return self.states[int(values[1])]

    def _remember(self, actions, extra_goals):
        key = digest({'actions': [action.to_dict() for action in actions],
                      'goals': {name: goal.to_dict() for name, goal in extra_goals.items()}})
        if key not in self.state_keys:
            self.state_keys[key] = len(self.states)
            self.states.append(([action.clone() for action in actions],
                                {name: goal.clone() for name, goal in extra_goals.items()}))
        return [1., float(self.state_keys[key])]

    def _sample(self, actions, extra_goals, end):
        scene = self.scenario.clone()
        all_actions = [*self.base_actions, *actions]
        scene.horizon_s = max(end, scene.time_quantum_s, *(action.get_end_s() for action in all_actions))
        if scene.horizon_s > self.scenario.horizon_s + 1e-8:
            raise PlannerError('ORACLE_HORIZON_INVALID', 'Проба вышла за исходный горизонт')
        return ScheduleCandidate(name='oracle-trial', scenario=scene,
            goals=Goals(name='oracle-goals', items={name: goal.clone() for name, goal in {**self.base_goals, **extra_goals}.items()}),
            actions=[action.clone() for action in all_actions])

    def transition(self, request):
        return self._query(request, 'transition')

    def operation(self, request):
        return self._query(request, 'operation')

    def _query(self, request, phase):
        self.counters[phase + '_provider_calls'] += 1
        goal = self.goals[request.after]
        answer = gds.DurationResult()
        answer.seconds = goal.duration_s if phase == 'operation' else 0.
        if phase == 'operation' and list(request.state) == [0.]:
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, 'nominal-duration-only'
            return answer
        self.assert_model_unchanged()
        key = (phase, tuple(request.state), request.after, float(request.start_seconds))
        if key in self.cache:
            self.counters['cache_hits'] += 1
            return self.cache[key]
        actions, extras = self._state(request.state)
        actions = [action.clone() for action in actions]
        extras = {name: item.clone() for name, item in extras.items()}
        start = self.origin_s + request.start_seconds
        operation = Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
            start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
        sample_actions = [*actions, operation] if phase == 'operation' else actions
        placed = {action.goal_id for action in sample_actions}
        mandatory = {item.name for item in self.goals if not item.optional}
        end = self.forecast_end_s if phase == 'operation' and mandatory <= placed else start + (goal.duration_s if phase == 'operation' else 0.)
        sample = self._sample(sample_actions, extras, end)
        context = ProbeContext(self)
        query = GdsQuery(phase, goal.clone(), start, goal.duration_s, sample)
        try:
            decision = self.adapter.bridge(query, context)
        except PlannerError as error:
            if error.code != 'ORACLE_BUDGET_EXHAUSTED':
                raise
            decision = OracleDecision(goal.duration_s, 'TIMEOUT', diagnostic=str(error))
        if (not isinstance(decision, OracleDecision) or decision.status not in {'FEASIBLE', 'INFEASIBLE', 'UNKNOWN', 'TIMEOUT'}
                or type(decision.seconds) not in (int, float) or not math.isfinite(decision.seconds) or decision.seconds < 0):
            raise PlannerError('ORACLE_RESULT_INVALID', 'Нужен OracleDecision с конечной длительностью и явным статусом')
        answer.status = getattr(gds.DurationStatus, decision.status)
        answer.seconds, answer.diagnostic = decision.seconds, decision.diagnostic
        receipt = context.receipts.get(id(decision.execution)) if decision.execution is not None else None
        if receipt is not None:
            self.violation_codes.update(receipt['codes'])
        if decision.status == 'FEASIBLE':
            if phase == 'operation':
                if decision.seconds < goal.duration_s:
                    raise PlannerError('ORACLE_RESULT_INVALID', 'Длительность меньше требуемой цели')
                operation.duration_s = decision.seconds
                actions.append(operation)
                verified = self._sample(actions, extras, max(end, operation.get_end_s()))
                if receipt is None or not receipt['success'] or receipt['identity'] != schedule_hash(verified):
                    raise PlannerError('ORACLE_RESULT_UNCONFIRMED', 'Допустимость требует расчёта именно этой типовой программы')
            elif decision.seconds:
                action = decision.action
                if (not isinstance(action, Action) or not math.isclose(action.start_s, start, abs_tol=1e-8)
                        or not math.isclose(action.duration_s, decision.seconds, abs_tol=1e-8)
                        or action.name in {item.name for item in [*self.base_actions, *actions]}):
                    raise PlannerError('ORACLE_TRANSITION_REQUIRED', 'Ненулевое управление требует собственной команды с точным интервалом')
                transition_goal = ObservationGoal(name=action.goal_id, kind=action.kind, target_id=action.target_id,
                    duration_s=action.duration_s, resources=action.resources, parameters=action.parameters,
                    windows=[TimeWindow(name='transition-window', start_s=start, end_s=action.get_end_s())])
                if transition_goal.name in self.base_goals or transition_goal.name in extras:
                    raise PlannerError('ORACLE_TRANSITION_REQUIRED', 'У команды перехода должно быть отдельное имя цели')
                actions.append(action.clone())
                extras[transition_goal.name] = transition_goal
            elif decision.action is not None:
                raise PlannerError('ORACLE_RESULT_INVALID', 'Нулевая длительность не содержит команды')
            answer.end_state = self._remember(actions, extras)
        answer.certificate = digest({'inputs': self.identity, 'query': key, 'seconds': decision.seconds,
            'status': decision.status, 'state': list(answer.end_state)})
        if phase == 'transition' and decision.status == 'FEASIBLE' and decision.seconds:
            self.exports[answer.certificate] = (decision.action.clone(), extras[decision.action.goal_id].clone())
        self.cache[key] = answer
        return answer

    def transition_action(self, goal, start_s, duration_s, *, certificate):
        """Выгрузить ту же команду, которая вошла в подтверждённую историю поиска."""
        if certificate not in self.exports:
            raise PlannerError('ORACLE_TRANSITION_REQUIRED', 'Нет команды для выбранного перехода')
        action, transition_goal = self.exports[certificate]
        if not math.isclose(action.start_s, start_s, abs_tol=1e-8) or action.duration_s > duration_s + 1e-8:
            raise PlannerError('ORACLE_TRANSITION_REQUIRED', 'Интервал GDS не покрывает физическую команду')
        return action.clone(), transition_goal.clone()

    def install(self, problem, *, operation_wrapper=None):
        function = operation_wrapper(self.operation) if operation_wrapper else self.operation
        problem.set_duration_provider(function, 'shared-prefix-oracle-1.0')
        problem.set_transition_provider(self.transition, 'shared-prefix-oracle-1.0', True)

    def diagnostics(self):
        return {**self.counters, 'mode': 'full-prefix-replay', 'violation_codes': sorted(self.violation_codes),
                'budget_exhausted': self.budget_exhausted}
